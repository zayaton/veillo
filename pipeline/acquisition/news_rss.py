"""News collection through RSS (in addition to the expert's URLs).

RSS is an XML format made for machines: each <item> has a title, link, pubDate, description and
source, so no HTML guessing is needed. We query the Google News RSS search endpoint:

    https://news.google.com/rss/search?q="Competitor" (kw1 OR kw2) when:183d&hl=fr&gl=FR&ceid=FR:fr

hl/gl/ceid follow the project's region and languages. We also read the RSS feeds discovered on the
expert's own sites. Limitation: Google News links are encrypted redirects, so for those items we keep
title + summary + publisher + date (not the full article body).
"""
import html as htmlmod
import re
from urllib.parse import quote_plus

import feedparser

from pipeline import config
from pipeline.acquisition import politeness
from pipeline.acquisition.scraper import iso_date
from storage.schemas import REGIONS

TAG = re.compile(r"<[^>]+>")


def _clean(s):
    return re.sub(r"\s+", " ", htmlmod.unescape(TAG.sub(" ", s or ""))).strip()


def _when(days):
    """Google News time filter: 'when:183d' = published in the last 183 days."""
    return f"when:{int(days)}d"


def build_queries(project, days):
    """One query per entity: "Name" (or "Alias") combined with the project keywords."""
    keywords = [k for k in project.get("keywords", []) if k][:4]
    kw_part = (" (" + " OR ".join(f'"{k}"' if " " in k else k for k in keywords) + ")") if keywords else ""
    entities = []
    company = project.get("company") or {}
    if company.get("name"):
        entities.append((company["name"], company.get("aliases", [])))
    for c in project.get("competitors", []):
        entities.append((c["name"], c.get("aliases", [])))
    queries = []
    for name, aliases in entities:
        names = [name] + [a for a in aliases if a][:2]
        name_part = "(" + " OR ".join(f'"{n}"' for n in names) + ")"
        queries.append((name, f"{name_part}{kw_part} {_when(days)}"))
        queries.append((name, f"{name_part} {_when(days)}"))     # broader: the entity alone
    return queries


def editions(project):
    langs = set(project.get("languages", ["en", "fr"]))
    eds = REGIONS.get(project.get("region", "global"), REGIONS["global"])
    keep = [e for e in eds if e[0].split("-")[0] in langs]
    return keep or eds[:1]


def parse_feed(content, query=None, entity=None, lang=None):
    feed = feedparser.parse(content)
    items = []
    for e in feed.entries[:config.MAX_NEWS_PER_QUERY]:
        title = _clean(e.get("title"))
        source = None
        if e.get("source"):
            source = e.source.get("title")
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        summary = _clean(e.get("summary") or e.get("description"))
        if summary.startswith(title):
            summary = summary[len(title):].strip(" -–")
        if source and summary.endswith(source):
            summary = summary[: -len(source)].strip()
        text = (title + ". " + summary).strip() if summary and summary != title else title
        items.append({"source_type": "news", "url": e.get("link"), "title": title, "text": text,
                      "published_at": iso_date(e.get("published") or e.get("updated")),
                      "news_source": source, "query": query, "owner": None,
                      "lang_hint": lang, "author": e.get("author")})
    return items


def google_news(project, days, on_query=None):
    out = []
    for entity, q in build_queries(project, days):
        for hl, gl, ceid in editions(project):
            url = (f"https://news.google.com/rss/search?q={quote_plus(q)}"
                   f"&hl={hl}&gl={gl}&ceid={ceid}")
            r = politeness.polite_get(url, check_robots=False)
            if r is None or r.status_code != 200:
                continue
            items = parse_feed(r.content, query=q, entity=entity, lang=hl.split("-")[0])
            for it in items:
                it.update(domain="news.google.com", platform="google_news", format="xml")
            out += items
            if on_query:
                on_query(q, len(items))
    return out


def site_feeds(feed_urls, owner=None):
    out = []
    for url in feed_urls:
        r = politeness.polite_get(url)
        if r is None or r.status_code != 200:
            continue
        items = parse_feed(r.content, query=None)
        for it in items:
            it.update(owner=owner, domain=politeness.domain_of(it["url"] or url), platform="site_rss", format="xml")
        out += items
    return out
