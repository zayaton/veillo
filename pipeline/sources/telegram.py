"""Telegram public channels (HTML, no key).

Every public channel has a web preview, https://t.me/s/<channel>, that lists its last ~20 posts
as HTML. We scrape it with BeautifulSoup and go back in time with ?before=<post id> (3 pages max):

    <div class="tgme_widget_message" data-post="channel/1234">
      <div class="tgme_widget_message_text">... the post ...</div>
      <span class="tgme_widget_message_views">12.3K</span>
      <time datetime="2026-12-03T10:15:00+00:00">
"""
import re

from bs4 import BeautifulSoup

from pipeline.acquisition import politeness
from pipeline.sources import accounts
from pipeline.sources.common import doc, iso_date, since

PAGES = 3


def views(s):
    """'12.3K' -> 12300"""
    m = re.match(r"([\d.,]+)\s*([KM]?)", (s or "").strip(), re.I)
    if not m:
        return 0
    v = float(m.group(1).replace(",", "."))
    return int(v * {"": 1, "K": 1_000, "M": 1_000_000}[m.group(2).upper()])


def channel_posts(channel, cutoff, owner=None):
    out, before = [], None
    for _ in range(PAGES):
        url = f"https://t.me/s/{channel}" + (f"?before={before}" if before else "")
        r = politeness.polite_get(url, check_robots=False)
        if r is None or r.status_code != 200:
            break
        soup = BeautifulSoup(r.text, "lxml")
        msgs = soup.select("div.tgme_widget_message[data-post]")
        if not msgs:
            break
        oldest = None
        for m in msgs:
            post = m["data-post"]
            num = int(post.rsplit("/", 1)[-1]) if post.rsplit("/", 1)[-1].isdigit() else None
            oldest = num if oldest is None or (num and num < oldest) else oldest
            body = m.select_one(".tgme_widget_message_text")
            t = m.select_one("time[datetime]")
            date = iso_date(t["datetime"]) if t else None
            if not body or (date and date < cutoff):
                continue
            text = body.get_text(" ", strip=True)
            v = m.select_one(".tgme_widget_message_views")
            out.append(doc("social", "telegram", "html", url=f"https://t.me/{post}", title=text[:120], text=text,
                           published_at=date, news_source="t.me/" + channel, domain="t.me", owner=owner,
                           engagement=views(v.get_text() if v else "")))
        if not oldest or oldest <= 1:
            break
        before = oldest
        last = msgs[0].select_one("time[datetime]")
        if last and iso_date(last["datetime"]) and iso_date(last["datetime"]) < cutoff:
            break
    return out


def collect(project, ctx):
    cutoff = since(ctx.get("days", 183)).isoformat()
    out = []
    chans = accounts.of_project(project, "telegram")
    for a in chans:
        posts = channel_posts(a["handle"], cutoff, owner=a.get("owner"))
        out += posts
        ctx["log"](f"Telegram: {len(posts)} posts from t.me/{a['handle']}")
    if not chans:
        ctx["log"]("Telegram: no public channel listed (add one on the Sources page)")
    return {"docs": out, "metrics": []}
