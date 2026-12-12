"""Wikipedia pageviews (Wikimedia REST API, JSON, no key): how many people read each entity's
article every day. A free proxy of PUBLIC INTEREST, available for years back, so even the first
collection gives a full time series (used for the trend chart and the forecast).

    https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/
        Saucony/daily/20260601/20261211

The article of each entity is the Wikipedia URL the expert kept on the Sources page, or else the
best match of the Wikipedia search API (pipeline/discovery/wikipedia.py).
"""
import datetime as dt
import re
from urllib.parse import quote, unquote, urlparse

from pipeline.discovery import wikipedia
from pipeline.sources.common import entities, get_json, metric

API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/{lang}.wikipedia/all-access/user/{title}/daily/{start}/{end}"


def _article_from_urls(project, name):
    for u in project.get("urls", []):
        if (u.get("owner") or "") != name or not u.get("selected", True):
            continue
        p = urlparse(u["url"])
        m = re.match(r"([a-z]{2})\.(?:m\.)?wikipedia\.org$", p.netloc)
        if m and p.path.startswith("/wiki/"):
            return m.group(1), unquote(p.path[6:])
    return None


def collect(project, ctx):
    days = max(ctx.get("days", 183), 92)          # at least 3 months, so a trend is visible
    end = dt.date.today() - dt.timedelta(days=1)
    start = end - dt.timedelta(days=days)
    langs = [l for l in project.get("languages", ["en"]) if l in ("en", "fr")] or ["en"]
    metrics = []
    for name, _, _ in entities(project):
        found = _article_from_urls(project, name)
        if not found:
            for lang in langs:
                try:
                    art = wikipedia.find_article(name, lang, project.get("domain", ""))
                except Exception:
                    art = None
                if art:
                    found = (lang, art["title"])
                    break
        if not found:
            ctx["log"](f"Wikipedia pageviews: no article found for {name}")
            continue
        lang, title = found
        url = API.format(lang=lang, title=quote(title.replace(" ", "_"), safe=""),
                         start=start.strftime("%Y%m%d"), end=end.strftime("%Y%m%d"))
        data = get_json(url) or {}
        items = data.get("items") or []
        for it in items:
            ts = it.get("timestamp", "")
            metrics.append(metric("wikipedia", name, "pageviews", f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}",
                                  it.get("views"), "views", f"{lang}: {title}"))
        ctx["log"](f"Wikipedia pageviews: {len(items)} days for {name} ({lang}: {title})")
    return {"docs": [], "metrics": metrics}
