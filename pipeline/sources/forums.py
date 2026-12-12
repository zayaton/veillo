"""Two open community APIs (JSON, no key):

HACKER NEWS through Algolia's search API (the tech community's main forum):
    GET https://hn.algolia.com/api/v1/search_by_date?query="Saucony"&tags=(story,comment)
        &numericFilters=created_at_i>1733900000&hitsPerPage=100

LEMMY, the Reddit-like forum of the fediverse (lemmy.world federates the other servers):
    GET https://lemmy.world/api/v3/search?q=Saucony&type_=Posts&sort=New&limit=50
"""
import datetime as dt

from pipeline.sources.common import doc, entities, get_json, iso_date, since, strip_html


def hackernews(project, ctx):
    cutoff = int(since(ctx.get("days", 183)).timestamp())
    out = []
    for name, aliases, _ in entities(project):
        data = get_json("https://hn.algolia.com/api/v1/search_by_date",
                        params={"query": f'"{name}"', "tags": "(story,comment)",
                                "numericFilters": f"created_at_i>{cutoff}", "hitsPerPage": 100}) or {}
        hits = data.get("hits", [])
        for h in hits:
            is_story = "story" in (h.get("_tags") or [])
            title = h.get("title") or h.get("story_title") or ""
            body = strip_html(h.get("story_text") or h.get("comment_text") or "")
            text = (title + ". " + body).strip(" .") if is_story else body
            out.append(doc("social", "hackernews", "json",
                           url=f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                           title=title[:300] or text[:120], text=text[:8000], author=h.get("author"),
                           published_at=dt.datetime.utcfromtimestamp(h.get("created_at_i", 0)).isoformat(timespec="seconds"),
                           news_source="Hacker News", domain="news.ycombinator.com", lang_hint="en",
                           engagement=(h.get("points") or 0) + (h.get("num_comments") or 0), query=name))
        ctx["log"](f"Hacker News: {len(hits)} stories and comments about {name}")
    return {"docs": out, "metrics": []}


def lemmy(project, ctx):
    cutoff = since(ctx.get("days", 183)).isoformat()
    out, seen = [], set()
    for name, _, _ in entities(project):
        data = get_json("https://lemmy.world/api/v3/search",
                        params={"q": name, "type_": "Posts", "sort": "New", "limit": 50}) or {}
        n = 0
        for item in data.get("posts", []):
            post = item.get("post") or {}
            if post.get("ap_id") in seen or (post.get("published") or "") < cutoff:
                continue
            seen.add(post.get("ap_id"))
            text = ((post.get("name") or "") + ". " + (post.get("body") or "")).strip(" .")
            counts = item.get("counts") or {}
            out.append(doc("social", "lemmy", "json", url=post.get("ap_id"), title=post.get("name"),
                           text=text[:8000], published_at=iso_date(post.get("published")),
                           author=(item.get("creator") or {}).get("name"),
                           news_source="!" + ((item.get("community") or {}).get("name") or "lemmy"),
                           domain="lemmy.world", query=name,
                           engagement=(counts.get("score") or 0) + (counts.get("comments") or 0)))
            n += 1
        ctx["log"](f"Lemmy: {n} posts about {name}")
    return {"docs": out, "metrics": []}
