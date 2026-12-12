"""Extracts structured information from one HTML page (BeautifulSoup).

Order of preference for metadata:
  1. JSON-LD (schema.org NewsArticle / Article / Product) embedded in <script type="application/ld+json">
  2. OpenGraph / article meta tags (<meta property="og:title">, article:published_time ...)
  3. HTML tags (<title>, <time datetime>, <h1>)

Main text = boilerplate removal: drop script/style/nav/header/footer/aside/forms, then take <article>
or <main>, or else the block with the highest TEXT DENSITY (characters of text per tag).
Adaptive (adaptive.py): the block found on a site is remembered, and found again first on its next pages.

Speed: the crawler parses a page ONCE (soup_of) and hands that tree to scrape() and links(); only the
boilerplate removal needs its own tree, because it deletes tags.
"""
import json
import re

from bs4 import BeautifulSoup
from dateutil import parser as dateparser

BOILERPLATE = ["script", "style", "noscript", "nav", "header", "footer", "aside", "form",
               "iframe", "svg", "button", "select", "template"]
BOILERPLATE_HINTS = re.compile(r"(cookie|consent|newsletter|share|social|breadcrumb|menu|footer|"
                               r"header|sidebar|related|comment|popup|modal|banner|promo)", re.I)
WS = re.compile(r"\s+")


def soup_of(html):
    return BeautifulSoup(html, "lxml")


def iso_date(value):
    if not value:
        return None
    try:
        d = dateparser.parse(str(value), fuzzy=True)
        if d.tzinfo is not None:
            d = d.astimezone(tz=None).replace(tzinfo=None)
        if d.year < 1995 or d.year > 2100:
            return None
        return d.isoformat(timespec="seconds")
    except (ValueError, OverflowError, TypeError):
        return None


def json_ld_items(soup):
    """All JSON-LD objects of the page, flattened (handles lists, @graph and product listings)."""
    items = []
    for tag in soup.find_all("script", type=lambda t: t and "ld+json" in t.lower()):
        raw = tag.string or tag.get_text() or ""
        try:
            data = json.loads(raw.strip())
        except (ValueError, TypeError):
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                items.append(d)
                # @graph, and product listings: ItemList > itemListElement > ListItem > item
                for k in ("@graph", "itemListElement", "item", "mainEntity", "hasVariant"):
                    if isinstance(d.get(k), (dict, list)):
                        stack.append(d[k])
    return items


def ld_types(item):
    t = item.get("@type", [])
    return {x.lower() for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)}


def meta(soup, *names):
    for n in names:
        tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return None


def main_text(soup, memory=None, html=None):
    """memory (optional dict of the site, adaptive.py): memory["main"] is the fingerprint of the content
    block found last time; it is updated when we have to guess again."""
    from pipeline.acquisition import adaptive
    soup = BeautifulSoup(html if html is not None else str(soup), "lxml")   # work on a copy
    for tag in soup(BOILERPLATE):
        tag.decompose()
    for tag in soup.find_all(True, attrs={"class": BOILERPLATE_HINTS}):
        if tag.name not in ("body", "html", "main", "article"):
            tag.decompose()
    candidates = soup.find_all("article") or soup.find_all("main")
    node = None
    if not candidates and memory:                # adaptive: the block remembered for this site
        node = adaptive.relocate(soup, memory.get("main"))
        if node is not None and len(node.get_text(" ", strip=True)) < 200:
            node = None                          # found, but empty on this page: guess again
    if node is not None:
        pass
    elif candidates:
        node = max(candidates, key=lambda n: len(n.get_text(" ", strip=True)))
    else:
        # text-density heuristic: the div/section with the most text per tag
        best, best_score = soup.body or soup, 0
        for n in soup.find_all(["div", "section"]):
            text_len = len(n.get_text(" ", strip=True))
            if text_len < 200:
                continue
            tags = len(n.find_all(True)) + 1
            score = text_len / tags * min(text_len, 5000) ** 0.5
            if score > best_score:
                best, best_score = n, score
        node = best
        if memory is not None and node.name not in ("body", "html", "[document]"):
            memory["main"] = adaptive.fingerprint(node)   # guessed: remember it for the next pages
    parts = []
    for p in node.find_all(["h1", "h2", "h3", "p", "li", "blockquote", "td"]):
        t = WS.sub(" ", p.get_text(" ", strip=True))
        if len(t) > 30 or p.name.startswith("h"):
            parts.append(t)
    text = "\n".join(dict.fromkeys(parts))  # remove repeated paragraphs, keep order
    if len(text) < 200:
        text = WS.sub(" ", node.get_text(" ", strip=True))
    return text.strip()


def scrape(html, url, soup=None, memory=None):
    """Returns a dict with title, text, published_at, author, lang_hint.
    soup: the page already parsed by the caller (parsed here otherwise)."""
    soup = soup if soup is not None else soup_of(html)
    title = published = author = None
    for item in json_ld_items(soup):
        types = ld_types(item)
        if types & {"newsarticle", "article", "blogposting", "reportagenewsarticle", "webpage"}:
            title = title or item.get("headline") or item.get("name")
            published = published or item.get("datePublished") or item.get("dateCreated")
            a = item.get("author")
            if isinstance(a, list) and a:
                a = a[0]
            if isinstance(a, dict):
                a = a.get("name")
            author = author or (a if isinstance(a, str) else None)
    title = title or meta(soup, "og:title", "twitter:title")
    if not title and soup.title:
        title = soup.title.get_text(strip=True)
    if not title and soup.h1:
        title = soup.h1.get_text(strip=True)
    published = published or meta(soup, "article:published_time", "og:published_time",
                                  "datePublished", "pubdate", "date", "dc.date")
    if not published:
        t = soup.find("time", attrs={"datetime": True})
        published = t["datetime"] if t else None
    author = author or meta(soup, "author", "article:author")
    lang = soup.html.get("lang") if soup.html else None
    return {"title": WS.sub(" ", title or "").strip()[:300] or None,
            "text": main_text(soup, memory=memory, html=html),
            "published_at": iso_date(published),
            "author": author,
            "lang_hint": (lang or "")[:5].lower() or None}


def links(html, base_url, soup=None):
    """All <a href> of a page with their anchor text (used by the crawler)."""
    soup = soup if soup is not None else soup_of(html)
    out = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        out.append((href, a.get_text(" ", strip=True)[:120]))
    return out


def rss_links(soup, base_url):
    from urllib.parse import urljoin
    feeds = []
    for l in soup.find_all("link", href=True):
        t = (l.get("type") or "").lower()
        if "rss" in t or "atom" in t:
            feeds.append(urljoin(base_url, l["href"]))
    return feeds
