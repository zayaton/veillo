"""X / Twitter (API v2, JSON), with the expert's own Bearer token (X sells access to posts).

    GET https://api.x.com/2/tweets/search/recent
        ?query=("Saucony" OR "Saucony Running") -is:retweet lang:en
        &tweet.fields=created_at,public_metrics,lang,author_id&expansions=author_id&user.fields=username
        &max_results=100
"Recent search" covers the last 7 days, which suits continuous monitoring: every update adds the
new week. Engagement = likes + reposts + replies + quotes.
"""
import requests

from pipeline.sources import keys
from pipeline.sources.common import doc, entities, iso_date, lang_code

URL = "https://api.x.com/2/tweets/search/recent"


def collect(project, ctx):
    k = keys.key(ctx, "x")
    if not k:
        raise RuntimeError("no X key: connect X on the Connected accounts page")
    headers = {"Authorization": "Bearer " + k["bearer_token"]}
    langs = [l for l in project.get("languages") or ["en", "fr"] if l in ("en", "fr")]
    lang_part = (" (" + " OR ".join(f"lang:{l}" for l in langs) + ")") if langs else ""
    out = []
    for name, aliases, _ in entities(project):
        names = " OR ".join(f'"{n}"' for n in [name] + aliases[:2])
        params = {"query": f"({names}) -is:retweet{lang_part}", "max_results": 100,
                  "tweet.fields": "created_at,public_metrics,lang,author_id",
                  "expansions": "author_id", "user.fields": "username"}
        r = requests.get(URL, params=params, headers=headers, timeout=20)
        if r.status_code == 429:
            ctx["log"]("X: the hourly limit of your X plan is reached, the rest comes at the next update")
            break
        if r.status_code != 200:
            raise RuntimeError(f"X answered {r.status_code}: {keys._explain(r)}")
        data = r.json()
        users = {u["id"]: u.get("username") for u in (data.get("includes") or {}).get("users", [])}
        n = 0
        for t in data.get("data") or []:
            m = t.get("public_metrics") or {}
            user = users.get(t.get("author_id"), "i")
            out.append(doc("social", "x", "json", url=f"https://x.com/{user}/status/{t['id']}",
                           title=t.get("text", "")[:120], text=t.get("text"), author=user,
                           published_at=iso_date(t.get("created_at")), lang_hint=lang_code(t.get("lang")),
                           news_source="@" + user, domain="x.com", query=params["query"],
                           engagement=sum(m.get(f, 0) for f in ("like_count", "retweet_count", "reply_count", "quote_count"))))
            n += 1
        ctx["log"](f"X: {n} posts about {name}")
    return {"docs": out, "metrics": []}
