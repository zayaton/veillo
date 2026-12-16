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


# ------------------------------------------------------------------ the expert's own news feeds
# (teacher's request, 2026-12-16) The expert adds the newspapers and trade magazines they trust.
# They can paste the feed itself, or just the newspaper's website: we then look for its feed
# (<link rel="alternate" type="application/rss+xml"> in the page, then the usual addresses).
COMMON_PATHS = ("/feed", "/rss", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml", "/feeds/all.xml", "/rss/", "/feed/")


def _as_feed(url, content):
    """Feed summary if `content` is RSS/Atom with entries, else None."""
    feed = feedparser.parse(content)
    if not feed.entries or not (feed.feed.get("title") or len(feed.entries) >= 2):
        return None
    dates = [iso_date(e.get("published") or e.get("updated")) for e in feed.entries]
    dates = sorted(d for d in dates if d)
    site = feed.feed.get("link") or url
    return {"ok": True, "url": url, "title": _clean(feed.feed.get("title")) or politeness.domain_of(site),
            "site": politeness.domain_of(site) or politeness.domain_of(url), "items": len(feed.entries),
            "latest": dates[-1][:10] if dates else None,
            "sample": [_clean(e.get("title"))[:110] for e in feed.entries[:3]]}


def _quick_get(url, timeout=7):
    """One GET for the feed finder: a person is waiting, so short timeout and no per-site queue
    (we read a single public feed address, not crawling the site)."""
    import requests
    try:
        return politeness.session().get(url, timeout=timeout)
    except requests.RequestException:
        return None


def discover_feed(url):
    """Paste anything (feed or website) -> the feed's summary, or {'ok': False, 'error': ...}."""
    from urllib.parse import urljoin, urlparse
    from bs4 import BeautifulSoup
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    r = _quick_get(url, timeout=10)
    if r is None or r.status_code != 200:
        return {"ok": False, "url": url, "error": "This address doesn't answer" + (f" (error {r.status_code})" if r is not None else "")}
    found = _as_feed(r.url, r.content)
    if found:
        return found
    # a web page: its declared feeds, then the usual addresses
    candidates = []
    try:
        candidates += scraper_rss_links(BeautifulSoup(r.content, "lxml"), r.url)
    except Exception:
        pass
    root = "{0.scheme}://{0.netloc}".format(urlparse(r.url))
    candidates += [urljoin(root, p) for p in COMMON_PATHS]
    seen = set()
    for c in candidates:
        if c in seen or "comments" in c:
            continue
        seen.add(c)
        rr = _quick_get(c, timeout=6)
        if rr is not None and rr.status_code == 200:
            found = _as_feed(rr.url, rr.content)
            if found:
                return found
        if len(seen) >= 5:
            break
    return {"ok": False, "url": url, "error": "We couldn't find a news feed on this site"}


def scraper_rss_links(soup, base):
    from pipeline.acquisition.scraper import rss_links
    return rss_links(soup, base)


def suggest_feeds(project, limit=6):
    """The publishers that write most about this market (one Google News search), with their feed.
    Data-driven: no hand-made list of newspapers that would be wrong for most industries."""
    from collections import Counter
    from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
    keywords = [k for k in project.get("keywords", []) if k][:3]
    names = [project.get("company", {}).get("name")] + [c["name"] for c in project.get("competitors", [])][:3]
    q = " OR ".join(f'"{n}"' for n in names if n)
    if keywords:
        q = f"({q}) OR ({' OR '.join(keywords)})"
    publishers = Counter()
    for hl, gl, ceid in editions(project)[:2]:
        r = politeness.polite_get(f"https://news.google.com/rss/search?q={quote_plus(q + ' when:90d')}&hl={hl}&gl={gl}&ceid={ceid}",
                                  check_robots=False)
        if r is None or r.status_code != 200:
            continue
        for e in feedparser.parse(r.content).entries:
            src = e.get("source") or {}
            href = src.get("href")
            if href and "google." not in href:
                publishers[(href.rstrip("/"), src.get("title") or politeness.domain_of(href))] += 1
    top = [p for p, _ in publishers.most_common(limit * 2)]
    found = []
    ex = ThreadPoolExecutor(max_workers=len(top) or 1)
    futures = {ex.submit(discover_feed, p[0]): p for p in top}
    try:
        for fut in as_completed(futures, timeout=30):     # never keep the expert waiting long
            found.append((futures[fut], fut.result()))
    except TimeoutError:
        pass
    ex.shutdown(wait=False, cancel_futures=True)
    found.sort(key=lambda x: -publishers[x[0]])
    out = []
    for (href, name), f in found:
        if f.get("ok"):
            f["why"] = f"{publishers[(href, name)]} recent articles about your market"
            f["title"] = name or f["title"]
            out.append(f)
        if len(out) >= limit:
            break
    return out


def _fold(s):
    from pipeline.processing.nlp.preprocess import fold
    return fold(s)


def relevance_terms(project):
    """Words that make an article relevant: entity names, aliases, keywords (accents folded)."""
    terms = []
    for c in [project.get("company") or {}] + list(project.get("competitors", [])):
        terms += [c.get("name")] + list(c.get("aliases") or [])
    terms += list(project.get("keywords") or [])
    return [_fold(t) for t in terms if t and len(t) > 1]


def expert_feeds(project, days):
    """Reads the feeds the expert added. A general newspaper publishes about everything, so only
    the articles that name a brand or a keyword of the project are kept."""
    import datetime as dt
    terms = relevance_terms(project)
    rx = re.compile(r"(?<!\w)(" + "|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True)) + r")", re.I) if terms else None
    cutoff = (dt.datetime.utcnow() - dt.timedelta(days=days)).isoformat()
    out, stats = [], []
    for f in project.get("feeds") or []:
        if not f.get("selected", True):
            continue
        r = politeness.polite_get(f["url"], check_robots=False)
        if r is None or r.status_code != 200:
            stats.append((f.get("title") or f["url"], 0, 0))
            continue
        items = parse_feed(r.content)
        kept = [it for it in items if (not it.get("published_at") or it["published_at"] >= cutoff)
                and rx and rx.search(_fold((it.get("title") or "") + " " + (it.get("text") or "")))]
        for it in kept:
            it.update(domain=politeness.domain_of(it["url"] or f["url"]), platform="expert_rss", format="xml",
                      news_source=f.get("title") or politeness.domain_of(f["url"]))
        out += kept
        stats.append((f.get("title") or f["url"], len(items), len(kept)))
    return out, stats
