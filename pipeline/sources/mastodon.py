"""Mastodon (fediverse, JSON API, no key).

Without an account, Mastodon only lets bots read HASHTAG timelines, so we turn each entity and each
one-word keyword into a hashtag:  "On Running" -> #OnRunning, "Saucony" -> #Saucony.
    GET https://mastodon.social/api/v1/timelines/tag/Saucony?limit=40        (newest first)
    GET ...?limit=40&max_id=<id of the last post>                            (next page = older)
With MASTODON_TOKEN in .env (a free account's access token) the full-text search is used as well.
mastodon.social federates posts from thousands of other servers, so one server is enough.
"""
import os
import re

from pipeline.sources.common import doc, entities, get_json, iso_date, lang_code, since, strip_html

PAGES = 3


def hashtag(name):
    return re.sub(r"[^0-9A-Za-z]", "", name.title() if " " in name else name)


def _post(s, query, tag=None):
    text = strip_html(s.get("content"))
    if s.get("spoiler_text"):
        text = s["spoiler_text"] + ". " + text
    acct = (s.get("account") or {}).get("acct")
    return doc("social", "mastodon", "json", url=s.get("url") or s.get("uri"), title=text[:120], text=text,
               author=acct, published_at=iso_date(s.get("created_at")), lang_hint=lang_code(s.get("language")),
               news_source="@" + (acct or "?"), domain=(s.get("url") or "").split("/")[2] if s.get("url") else None,
               engagement=(s.get("favourites_count") or 0) + (s.get("reblogs_count") or 0), query=query)


def collect(project, ctx):
    instance = os.environ.get("MASTODON_INSTANCE", "mastodon.social")
    token = os.environ.get("MASTODON_TOKEN")
    cutoff = since(ctx.get("days", 183)).isoformat()
    tags = []
    for name, aliases, _ in entities(project):
        tags += [hashtag(n) for n in [name] + aliases[:1]]
    # only the brands' hashtags: generic ones (#price, #trail) bring hundreds of unrelated posts
    tags = list(dict.fromkeys(t for t in tags if len(t) > 2))
    out, seen = [], set()
    for tag in tags:
        max_id, n = None, 0
        for _ in range(PAGES):
            params = {"limit": 40}
            if max_id:
                params["max_id"] = max_id
            data = get_json(f"https://{instance}/api/v1/timelines/tag/{tag}", params=params) or []
            if not data:
                break
            for s in data:
                if s.get("id") in seen or (s.get("created_at") or "") < cutoff:
                    continue
                seen.add(s.get("id"))
                out.append(_post(s, "#" + tag))
                n += 1
            max_id = data[-1].get("id")
            if (data[-1].get("created_at") or "") < cutoff:
                break
        ctx["log"](f"Mastodon: {n} posts with #{tag}")
    if token:
        for name, _, _ in entities(project):
            data = get_json(f"https://{instance}/api/v2/search", params={"q": f'"{name}"', "type": "statuses", "limit": 40},
                            headers={"Authorization": f"Bearer {token}"}) or {}
            for s in data.get("statuses", []):
                if s.get("id") not in seen and (s.get("created_at") or "") >= cutoff:
                    seen.add(s.get("id"))
                    out.append(_post(s, name))
    return {"docs": out, "metrics": []}
