"""Breadth-first crawler (Web Crawling course).

The web is a graph: pages are nodes, links are edges. Starting from a seed URL we explore the site
level by level with a FIFO queue (the FRONTIER) and a VISITED set:

    frontier = [(seed, depth 0)]
    while frontier and pages < limit:
        url, depth = frontier.pop_front()
        skip if visited or forbidden by robots.txt
        download, scrape, then push its same-site links with depth + 1 (if depth + 1 <= MAX_DEPTH)

Two refinements:
  * URL normalisation (politeness.normalize_url) so /a, /a/ and /a?utm_source=x are ONE page.
  * Focused crawling: links whose URL or anchor text contain a project keyword are put at the
    FRONT of the queue (appendleft), so relevant pages are reached before the page limit.
    This turns plain BFS into a light best-first search.
  * sitemap.xml (sitemap.py): deep pages listed by the site itself are added at depth 1.

When the plain HTML is not enough (rendering.py): data embedded as JSON in the page, the public
catalogue of Shopify stores, and a headless browser for pages built with JavaScript.

Sites behind Cloudflare's "Just a moment..." check (e.g. iam.ma): a plain download gets a 403, but a
real browser passes the check by itself. If robots.txt allows us, the site is then read page by page
with the headless browser (browser_mode), same User-Agent, same delay, nothing faked. A site that
still refuses (CAPTCHA, browser refused too) is reported in found["blocked"], never forced.

Ideas taken from Scrapling (similar.py, adaptive.py, politeness.py):
  * the frontier is downloaded PAGES_IN_PARALLEL_PER_SITE pages at a time (a small batch), the delay
    between two request starts on one site still applies, and the autothrottle stretches it if the site slows;
  * listing pages without structured data: the repeated product cards are found by look-alike (find_similar);
  * the site's content block and product card are remembered in MongoDB for the next update (adaptive).

The crawler also REMEMBERS what it cannot read as a page, for the other connectors (found={}):
links to PDF files (pipeline/sources/files.py) and the site's social media accounts
(pipeline/sources/accounts.py: YouTube channel, Telegram channel...).
"""
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from pipeline import config
from pipeline.acquisition import adaptive, politeness, rendering, scraper, similar, sitemap, products as products_mod
from pipeline.sources import accounts

SKIP_EXT = re.compile(r"\.(jpg|jpeg|png|gif|webp|svg|ico|css|js|zip|rar|gz|mp3|mp4|avi|mov|pdf|"
                      r"docx?|xlsx?|pptx?|woff2?|ttf|eot|xml|json)(\?|$)", re.I)
PDF = re.compile(r"\.pdf(\?|$)", re.I)
SKIP_PATH = re.compile(r"/(login|signin|sign-in|register|account|cart|panier|checkout|wishlist|"
                       r"cdn-cgi|wp-admin|wp-json|feed|tag|search|recherche)(/|$|\?)", re.I)


class _Rendered:
    """A page read by the browser, shaped like a normal download."""
    def __init__(self, url, html):
        self.url, self.text, self.status_code = url, html, 200
        self.headers = {"Content-Type": "text/html"}


def _fetch(url, browser_mode):
    if not browser_mode:
        return politeness.polite_get(url)
    html = rendering.render(url)
    return _Rendered(url, html) if html else None


def crawl_site(seed_url, keywords, owner=None, max_pages=None, max_depth=None, on_page=None,
               should_stop=None, found=None, use_sitemap=True):
    """Crawls one site. Returns (pages, products) as lists of partial raw records.
    found (optional dict) receives pdf_links, socials and sitemap stats for the other connectors."""
    found = found if found is not None else {}
    found.setdefault("pdf_links", [])
    found.setdefault("socials", [])
    found.setdefault("rendered", 0)
    found.setdefault("embedded", 0)
    found.setdefault("cards", 0)
    found.setdefault("api", 0)
    shopify = False
    pdf_seen = set()
    max_pages = max_pages or config.MAX_PAGES_PER_SITE
    max_depth = config.MAX_DEPTH if max_depth is None else max_depth
    seed = politeness.normalize_url(seed_url)
    if not seed:
        return [], []
    site = politeness.site_key(seed)
    kw = [k.lower() for k in keywords if k]
    memory = adaptive.load(site)            # where the content and the product cards were last time
    found["remembered"] = bool(memory)
    pool = ThreadPoolExecutor(max_workers=max(1, config.PAGES_IN_PARALLEL_PER_SITE))
    batch_size = max(1, config.PAGES_IN_PARALLEL_PER_SITE)

    frontier = deque([(seed, 0)])
    queued = {seed}
    visited = set()
    pages, prods = [], []
    fetched = 0
    browser_mode = False            # True when the site is read with the browser (Cloudflare check)
    ready = deque()                 # downloaded, waiting to be read: (url, depth, response)
    while (frontier or ready) and fetched + len(ready) <= max_pages:
        if should_stop and should_stop():
            break
        if not ready:               # download the next small batch in parallel
            batch = []
            while frontier and len(batch) < min(batch_size, max_pages - fetched):
                u, d = frontier.popleft()
                if u not in visited:
                    visited.add(u)
                    batch.append((u, d))
            if not batch:
                break
            # the home page alone first: its links and sitemap feed the rest
            if fetched == 0:
                batch, rest = batch[:1], batch[1:]
                for u, d in reversed(rest):
                    visited.discard(u)
                    frontier.appendleft((u, d))
            for (u, d), r in zip(batch, pool.map(lambda x: _fetch(x[0], browser_mode), batch)):
                ready.append((u, d, r))
        url, depth, resp = ready.popleft()
        fetched += 1
        why = rendering.blocked_reason(resp)
        if why and depth == 0 and "Cloudflare" in why and not browser_mode:
            html = rendering.render(url)      # a real browser passes Cloudflare's check by itself
            if html and "just a moment" not in html[:3000].lower():
                browser_mode = True
                found["browser_mode"] = True
                max_pages = min(max_pages, 20)  # a browser is slower: fewer pages for this site
                resp, why = _Rendered(url, html), None
        if why and depth == 0:          # the home page itself refuses robots: we stop here
            found["blocked"] = why
            break
        if resp is None or resp.status_code != 200 or not politeness.is_html(resp):
            continue
        final_url = politeness.normalize_url(resp.url) or url
        if politeness.site_key(final_url) != site and depth == 0:
            site = politeness.site_key(final_url)  # the seed redirected (e.g. to www. or /fr)
            shopify = rendering.is_shopify(resp)
        elif depth == 0:
            shopify = rendering.is_shopify(resp)
        html = resp.text[:config.MAX_HTML_BYTES]
        soup = scraper.soup_of(html)                   # parsed ONCE, shared by every step below
        info = scraper.scrape(html, final_url, soup=soup, memory=memory)
        api = []                                       # JSON the page loaded from the site's API
        if (not browser_mode and len(info.get("text") or "") < 300
                and found["rendered"] < rendering.RENDER_PER_SITE):
            rendered = rendering.render(final_url, captured=api)   # a JavaScript page: a real browser builds it
            if rendered:
                found["rendered"] += 1
                html = rendered[:config.MAX_HTML_BYTES]
                soup = scraper.soup_of(html)
                info = scraper.scrape(html, final_url, soup=soup, memory=memory)
        rec = dict(info, url=final_url, domain=politeness.domain_of(final_url), owner=owner,
                   source_type="page")
        pages.append(rec)
        found_here = products_mod.extract_products(soup, final_url)
        if not found_here:
            found_here = rendering.embedded_products(soup, html, extra_blobs=api)
            if shopify:                    # Shopify's page data counts in cents: 19500 = 195.00
                for p in found_here:
                    if not p.get("currency") and float(p["price"]).is_integer() and float(p["price"]) >= 1000:
                        p["price"] = str(float(p["price"]) / 100)
                        if p.get("old_price"):
                            p["old_price"] = str(float(p["old_price"]) / 100)
            found["embedded"] += len(found_here)
            found["api"] += len(api) if found_here else 0
        if not found_here:                 # a listing without data: the repeated cards (find_similar)
            found_here, sig = similar.listing_products(soup, final_url, remembered=memory.get("card"))
            if sig:
                memory["card"] = sig
                found["cards"] += len(found_here)
        for p in found_here:
            p = dict(p)
            link = p.pop("link", None)
            prods.append(dict(p, url=link if link and politeness.site_key(link) == site else final_url,
                              domain=rec["domain"], owner=owner,
                              source_type="product", title=p["product_name"],
                              lang_hint=info.get("lang_hint"), published_at=None))
        if on_page:
            on_page(final_url)

        page_links = scraper.links(html, final_url, soup=soup)
        if depth == 0:   # the home page footer links to the brand's social accounts
            found["socials"] += accounts.find_in_links([h for h, _ in page_links], owner=owner)
            if use_sitemap and max_depth > 0:
                try:
                    extra, total = sitemap.urls(final_url, keywords)
                except Exception:
                    extra, total = [], 0
                found["sitemap"] = {"listed": total, "used": len(extra)}
                for u in reversed(extra):
                    u = politeness.normalize_url(u)
                    if u and u not in queued:
                        queued.add(u)
                        frontier.appendleft((u, 1))
        for href, anchor in page_links:
            nxt = politeness.normalize_url(href, base=final_url)
            if nxt and PDF.search(nxt) and nxt not in pdf_seen and len(pdf_seen) < 40:
                pdf_seen.add(nxt)
                hay = (nxt + " " + anchor).lower()
                found["pdf_links"].append({"url": nxt, "anchor": anchor, "owner": owner, "depth": depth,
                                           "relevant": any(k in hay for k in kw)})
        if depth + 1 > max_depth:
            continue
        for href, anchor in page_links:
            nxt = politeness.normalize_url(href, base=final_url)
            if not nxt or nxt in queued or politeness.site_key(nxt) != site:
                continue
            if SKIP_EXT.search(nxt) or SKIP_PATH.search(nxt):
                continue
            queued.add(nxt)
            haystack = (nxt + " " + anchor).lower()
            if kw and any(k in haystack for k in kw):
                frontier.appendleft((nxt, depth + 1))     # focused: relevant links first
            else:
                frontier.append((nxt, depth + 1))
    pool.shutdown(wait=False, cancel_futures=True)
    if not found.get("blocked"):
        adaptive.save(site, memory)
    if shopify and not found.get("blocked"):    # the store's public catalogue: every product and price
        names = {p["product_name"].lower() for p in prods}
        full = rendering.shopify_products(seed)
        cur = next((c["currency"] for c in full if c.get("currency")), None)
        for p in prods:                 # prices read from the page data often lack the currency
            p["currency"] = p.get("currency") or cur
        cat = [c for c in full if c["product_name"].lower() not in names]
        found["catalogue"] = len(cat)
        for c in cat:
            prods.append(dict(c, domain=politeness.domain_of(c["url"]), owner=owner, source_type="product",
                              title=c["product_name"], lang_hint=None))
    return pages, prods