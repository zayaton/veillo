"""Bluesky (AT Protocol, JSON). Searching posts needs a session: create a free account and an
"app password" (Settings > Privacy and security > App passwords); the expert pastes both on the
"Connected accounts" page (BLUESKY_HANDLE + BLUESKY_APP_PASSWORD in .env as a fallback).

    POST https://bsky.social/xrpc/com.atproto.server.createSession   {identifier, password} -> accessJwt
    GET  https://bsky.social/xrpc/app.bsky.feed.searchPosts?q=Saucony&sort=latest&since=...&limit=100
A post's web address is https://bsky.app/profile/<handle>/post/<last part of its at:// uri>.
"""
import requests

from pipeline import config
from pipeline.sources import keys
from pipeline.sources.common import doc, entities, get_json, iso_date, lang_code, since

PDS = "https://bsky.social/xrpc"


def _session(k):
    r = requests.post(f"{PDS}/com.atproto.server.createSession",
                      json={"identifier": k["handle"], "password": k["app_password"]},
                      timeout=config.REQUEST_TIMEOUT)
    r.raise_for_status()
    return r.json()["accessJwt"]


def collect(project, ctx):
    k = keys.key(ctx, "bluesky")
    if not k:
        raise RuntimeError("no Bluesky key: connect Bluesky on the Connected accounts page")
    headers = {"Authorization": "Bearer " + _session(k)}
    start = since(ctx.get("days", 183)).strftime("%Y-%m-%dT%H:%M:%SZ")
    langs = project.get("languages") or ["en", "fr"]
    out, seen = [], set()
    for name, aliases, _ in entities(project):
        n = 0
        for q in [name] + aliases[:1]:
            params = {"q": f'"{q}"' if " " in q else q, "sort": "latest", "since": start, "limit": 100}
            if len(langs) == 1:
                params["lang"] = langs[0]
            data = get_json(f"{PDS}/app.bsky.feed.searchPosts", params=params, headers=headers) or {}
            for p in data.get("posts", []):
                if p.get("uri") in seen:
                    continue
                seen.add(p.get("uri"))
                rec = p.get("record") or {}
                handle = (p.get("author") or {}).get("handle", "")
                out.append(doc("social", "bluesky", "json",
                               url=f"https://bsky.app/profile/{handle}/post/{p['uri'].rsplit('/', 1)[-1]}",
                               title=(rec.get("text") or "")[:120], text=rec.get("text"), author=handle,
                               published_at=iso_date(rec.get("createdAt")),
                               lang_hint=lang_code((rec.get("langs") or [None])[0]),
                               news_source="@" + handle, domain="bsky.app", query=q,
                               engagement=(p.get("likeCount") or 0) + (p.get("repostCount") or 0) + (p.get("replyCount") or 0)))
                n += 1
        ctx["log"](f"Bluesky: {n} posts about {name}")
    return {"docs": out, "metrics": []}
