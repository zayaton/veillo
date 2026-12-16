"""TikTok (Research API, JSON), with the expert's research client key + secret.

    POST https://open.tiktokapis.com/v2/oauth/token/          grant_type=client_credentials -> token
    POST https://open.tiktokapis.com/v2/research/video/query/
         ?fields=id,video_description,create_time,username,like_count,comment_count,share_count,view_count
         {"query": {"or": [{"operation": "IN", "field_name": "keyword", "field_values": ["saucony", ...]}]},
          "start_date": "20261116", "end_date": "20261215", "max_count": 100}
The API accepts at most 30 days per request, so we ask for the last 30 days (enough for each update).
"""
import datetime as dt

import requests

from pipeline.sources import keys
from pipeline.sources.common import doc, entities

URL = "https://open.tiktokapis.com/v2/research/video/query/"
FIELDS = "id,video_description,create_time,username,like_count,comment_count,share_count,view_count"


def collect(project, ctx):
    k = keys.key(ctx, "tiktok")
    if not k:
        raise RuntimeError("no TikTok key: connect TikTok on the Connected accounts page")
    headers = {"Authorization": "Bearer " + keys.tiktok_token(k), "Content-Type": "application/json"}
    end = dt.date.today()
    start = end - dt.timedelta(days=min(29, ctx.get("days", 30)))
    out = []
    for name, aliases, _ in entities(project):
        words = [w.lower() for w in [name] + aliases[:2]]
        body = {"query": {"or": [{"operation": "IN", "field_name": "keyword", "field_values": words}]},
                "start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d"), "max_count": 100}
        r = requests.post(URL, params={"fields": FIELDS}, json=body, headers=headers, timeout=30)
        if r.status_code != 200:
            raise RuntimeError(f"TikTok answered {r.status_code}: {keys._explain(r)}")
        n = 0
        for v in (r.json().get("data") or {}).get("videos") or []:
            if not v.get("video_description"):
                continue
            user = v.get("username") or "user"
            out.append(doc("social", "tiktok", "json", url=f"https://www.tiktok.com/@{user}/video/{v['id']}",
                           title=v["video_description"][:120], text=v["video_description"], author=user,
                           published_at=dt.datetime.utcfromtimestamp(v.get("create_time") or 0).isoformat(timespec="seconds"),
                           news_source="TikTok · @" + user, domain="www.tiktok.com", query=" OR ".join(words),
                           engagement=sum(v.get(f) or 0 for f in ("like_count", "comment_count", "share_count"))))
            n += 1
        ctx["log"](f"TikTok: {n} videos about {name}")
    return {"docs": out, "metrics": []}
