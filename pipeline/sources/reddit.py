"""Reddit (official API, JSON). Since 2023 Reddit refuses anonymous bots, so this connector needs a
free "script" app: https://www.reddit.com/prefs/apps. The expert pastes its id + secret on the
"Connected accounts" page (REDDIT_CLIENT_ID + REDDIT_CLIENT_SECRET in .env as a fallback).

OAuth2 "client credentials" flow (application-only, read-only):
    POST https://www.reddit.com/api/v1/access_token   grant_type=client_credentials   -> bearer token
    GET  https://oauth.reddit.com/search?q="Saucony"&sort=new&t=year&limit=100
One post = title + text; engagement = score + number of comments.
"""
import datetime as dt
import requests

from pipeline import config
from pipeline.sources import keys
from pipeline.sources.common import doc, entities, get_json, since

UA = "python:veillo-ci:1.0 (educational competitive-intelligence project)"


def _token(k):
    r = requests.post("https://www.reddit.com/api/v1/access_token",
                      auth=(k["client_id"], k["client_secret"]),
                      data={"grant_type": "client_credentials"}, headers={"User-Agent": UA},
                      timeout=config.REQUEST_TIMEOUT)
    r.raise_for_status()
    return r.json()["access_token"]


def collect(project, ctx):
    days = ctx.get("days", 183)
    window = "week" if days <= 7 else "month" if days <= 31 else "year"
    k = keys.key(ctx, "reddit")
    if not k:
        raise RuntimeError("no Reddit key: connect Reddit on the Connected accounts page")
    headers = {"Authorization": f"bearer {_token(k)}", "User-Agent": UA}
    cutoff = since(days).timestamp()
    out, seen = [], set()
    for name, aliases, _ in entities(project):
        q = " OR ".join(f'"{n}"' for n in [name] + aliases[:2])
        data = get_json("https://oauth.reddit.com/search", params={"q": q, "sort": "new", "t": window,
                                                                   "limit": 100, "type": "link"},
                        headers=headers) or {}
        n = 0
        for child in (data.get("data") or {}).get("children", []):
            p = child.get("data") or {}
            if p.get("id") in seen or (p.get("created_utc") or 0) < cutoff or p.get("over_18"):
                continue
            seen.add(p.get("id"))
            text = ((p.get("title") or "") + ". " + (p.get("selftext") or "")).strip(" .")
            out.append(doc("social", "reddit", "json", url="https://www.reddit.com" + p.get("permalink", ""),
                           title=p.get("title"), text=text[:8000], author=p.get("author"),
                           published_at=dt.datetime.utcfromtimestamp(p["created_utc"]).isoformat(timespec="seconds"),
                           news_source="r/" + (p.get("subreddit") or "?"), domain="www.reddit.com",
                           engagement=(p.get("score") or 0) + (p.get("num_comments") or 0), query=q))
            n += 1
        ctx["log"](f"Reddit: {n} posts about {name}")
    return {"docs": out, "metrics": []}
