"""YouTube, in two levels:

1. WITHOUT a key (always): the brands' own channels. Every channel publishes an Atom/XML feed of
   its last 15 videos, with views and likes:
       https://www.youtube.com/feeds/videos.xml?channel_id=UC...
   The channel id is read from the channel page (<link rel="canonical" href=".../channel/UC...">).

2. WITH YOUTUBE_API_KEY (free, Google Cloud console > YouTube Data API v3, 10 000 units/day):
       search.list         videos about each entity (100 units per search)
       videos.list         their views, likes, comments (1 unit)
       commentThreads.list the viewers' comments of the most viewed videos (1 unit): real opinions
"""
import re

import feedparser

from pipeline.acquisition import politeness
from pipeline.sources import accounts
from pipeline.sources.common import doc, entities, get_json, iso_date, since, strip_html

API = "https://www.googleapis.com/youtube/v3"
CHANNEL_ID = re.compile(r'(?:"channelId":"|/channel/)(UC[\w\-]{22})')


def channel_id(handle):
    if handle.startswith("channel/"):
        return handle.split("/", 1)[1]
    r = politeness.polite_get(f"https://www.youtube.com/{handle}", check_robots=False,
                              headers={"Accept-Language": "en", "Cookie": "CONSENT=YES+1"})
    if r is None or r.status_code != 200:
        return None
    m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w\-]{22})"', r.text) \
        or CHANNEL_ID.search(r.text)
    return m.group(1) if m else None


def channel_feed(handle, owner, cutoff):
    cid = channel_id(handle)
    if not cid:
        return []
    r = politeness.polite_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", check_robots=False)
    if r is None or r.status_code != 200:
        return []
    out = []
    for e in feedparser.parse(r.content).entries:
        date = iso_date(e.get("published"))
        if date and date < cutoff:
            continue
        desc = (e.get("media_description") or e.get("summary") or "").strip()
        stats = e.get("media_statistics") or {}
        rating = e.get("media_starrating") or {}
        out.append(doc("video", "youtube", "xml", url=e.get("link"), title=e.get("title"),
                       text=(e.get("title", "") + ". " + desc).strip(" ."), published_at=date,
                       news_source="YouTube · " + (e.get("author") or handle), domain="www.youtube.com",
                       owner=owner, engagement=int(stats.get("views") or 0) + int(rating.get("count") or 0)))
    return out


def api_search(project, key, cutoff_iso, log):
    out = []
    for name, _, _ in entities(project):
        data = get_json(f"{API}/search", params={"key": key, "q": name, "type": "video", "part": "snippet",
                                                 "order": "relevance", "maxResults": 15,
                                                 "publishedAfter": cutoff_iso[:19] + "Z"}) or {}
        ids = [it["id"]["videoId"] for it in data.get("items", []) if it.get("id", {}).get("videoId")]
        if not ids:
            log(f"YouTube API: no video about {name}")
            continue
        vids = get_json(f"{API}/videos", params={"key": key, "id": ",".join(ids), "part": "snippet,statistics"}) or {}
        videos = sorted(vids.get("items", []), key=lambda v: -int(v.get("statistics", {}).get("viewCount", 0)))
        n_comments = 0
        for v in videos:
            sn, st = v.get("snippet", {}), v.get("statistics", {})
            out.append(doc("video", "youtube", "json", url=f"https://www.youtube.com/watch?v={v['id']}",
                           title=sn.get("title"), text=(sn.get("title", "") + ". " + sn.get("description", ""))[:6000],
                           published_at=iso_date(sn.get("publishedAt")), news_source="YouTube · " + sn.get("channelTitle", ""),
                           domain="www.youtube.com", query=name, lang_hint=sn.get("defaultAudioLanguage"),
                           engagement=int(st.get("viewCount", 0)) + int(st.get("likeCount", 0))))
        for v in videos[:4]:                               # comments of the 4 most viewed videos
            com = get_json(f"{API}/commentThreads", params={"key": key, "videoId": v["id"], "part": "snippet",
                                                            "maxResults": 50, "order": "relevance",
                                                            "textFormat": "plainText"}) or {}
            for c in com.get("items", []):
                s = (c.get("snippet", {}).get("topLevelComment") or {}).get("snippet", {})
                text = strip_html(s.get("textDisplay"))
                out.append(doc("social", "youtube", "json",
                               url=f"https://www.youtube.com/watch?v={v['id']}&lc={c.get('id')}",
                               title=text[:120], text=text, author=s.get("authorDisplayName"),
                               published_at=iso_date(s.get("publishedAt")), domain="www.youtube.com",
                               news_source="YouTube comments", owner=name, query=name,
                               engagement=int(s.get("likeCount") or 0)))
                n_comments += 1
        log(f"YouTube API: {len(videos)} videos and {n_comments} comments about {name}")
    return out


def collect(project, ctx):
    cutoff = since(ctx.get("days", 183)).isoformat()
    out = []
    chans = accounts.of_project(project, "youtube")
    for a in chans:
        vids = channel_feed(a["handle"], a.get("owner"), cutoff)
        out += vids
        ctx["log"](f"YouTube: {len(vids)} videos in the time range on the channel {a['handle']}")
    from pipeline.sources import keys
    key = (keys.key(ctx, "youtube") or {}).get("api_key")
    if key:
        out += api_search(project, key, cutoff, ctx["log"])
    elif not chans:
        ctx["log"]("YouTube: no channel found on the websites")
    elif not out:
        ctx["log"]("YouTube: the channels posted nothing in the time range")
    return {"docs": out, "metrics": []}
