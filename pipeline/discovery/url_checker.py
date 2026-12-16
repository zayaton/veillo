"""Checks a URL before the crawl and returns the badges shown on the URL page.

For each URL we download the page ONCE and look at:
  - HTTP status            -> reachable / unreachable
  - robots.txt             -> allowed / blocked for our bot (urllib.robotparser)
  - <link rel=alternate type=application/rss+xml>  -> RSS feed available
  - JSON-LD @type Product / Offer                   -> prices available
  - /sitemap.xml declared in robots.txt             -> sitemap
  - site type guessed from the signals              -> news / shop / encyclopedia / corporate
  - links to social media profiles (footer)         -> the brand's YouTube / Telegram / X... accounts
"""
from urllib.parse import urlparse

from pipeline import config
from pipeline.acquisition import politeness, rendering, scraper, products, stealth
from pipeline.sources import accounts


def check(url):
    norm = politeness.normalize_url(url if "://" in url else "https://" + url)
    if not norm:
        return {"url": url, "ok": False, "badges": [{"k": "bad", "label": "Not a valid address"}]}
    res = {"url": norm, "ok": False, "badges": [], "feeds": [], "kind": None, "title": None, "socials": []}
    allowed = politeness.allowed(norm)
    if not allowed:
        res["badges"].append({"k": "bad", "label": "Asks not to be read by tools"})
        res["kind"] = "blocked"
        return res
    r = politeness.polite_get(norm, timeout=10)
    if r is None:
        res["badges"].append({"k": "bad", "label": "Can't be reached"})
        return res
    why = rendering.blocked_reason(r)
    protected = False
    if why and config.SCRAPLING_STEALTH and stealth.available():
        page = stealth.impersonate_get(norm)          # fast Scrapling retry (Chrome impersonation)
        if stealth.passed(page):
            r, why, protected = page, None, True
        else:                                         # the crawler will still try the stealth browser
            res.update(ok=True, kind="protected", blocked=None)
            res["badges"].append({"k": "warn", "label": "Protected: stealth browser will try"})
            return res
    if why:
        res["badges"].append({"k": "bad", "label": "Blocks automated reading"})
        res["blocked"] = why
        return res
    if r.status_code >= 400:
        res["badges"].append({"k": "bad", "label": "Page not found" if r.status_code == 404 else f"Error {r.status_code}"})
        return res
    res["ok"] = True
    res["url"] = politeness.normalize_url(r.url) or norm
    res["badges"].append({"k": "good", "label": "Readable"})
    if protected:
        res["badges"].append({"k": "info", "label": "Protected: read with Scrapling"})
    if not politeness.is_html(r):
        res["badges"].append({"k": "warn", "label": "Not a web page"})
        return res
    soup = scraper.soup_of(r.text[:2_000_000])
    res["title"] = soup.title.get_text(strip=True)[:120] if soup.title else None
    # Wikipedia's feeds are its "recent changes" log, not news: ignored
    feeds = [] if "wikipedia.org" in res["url"] else scraper.rss_links(soup, res["url"])
    res["feeds"] = feeds[:3]
    if feeds:
        res["badges"].append({"k": "info", "label": "News feed"})
    shop = products.looks_like_shop(soup) or any(
        w in r.text[:400_000].lower() for w in ('"@type":"product"', '"@type": "product"', "add-to-cart",
                                               "ajouter au panier", "add to cart"))
    if rendering.is_shopify(r):
        res["badges"].append({"k": "info", "label": "Full catalogue"})
        shop = True
    elif not products.looks_like_shop(soup) and rendering.embedded_products(soup, r.text[:3_000_000]):
        shop = True
    if shop:
        res["badges"].append({"k": "info", "label": "Prices"})
    res["socials"] = accounts.find_in_links([h for h, _ in scraper.links(r.text[:2_000_000], res["url"])])
    if res["socials"]:
        res["badges"].append({"k": "info", "label": f"{len(res['socials'])} social account"
                                                    + ("s" if len(res["socials"]) > 1 else "")})
    rp = politeness.robots_for(res["url"])
    try:
        if rp.site_maps():
            res["sitemap"] = True       # used by the crawler; not worth a badge for the user
    except Exception:
        pass
    host = urlparse(res["url"]).netloc
    if "wikipedia.org" in host:
        kind = "encyclopedia"
    elif shop:
        kind = "shop"
    elif feeds or soup.find("article") or any("newsarticle" in scraper.ld_types(i)
                                               for i in scraper.json_ld_items(soup)):
        kind = "news / blog"
    else:
        kind = "corporate"
    res["kind"] = kind
    text_len = len(scraper.main_text(soup))
    if text_len < 300:     # built with JavaScript: the crawler will open it in a browser
        res["badges"].append({"k": "info", "label": "Read with a browser"} if rendering.playwright_available()
                             else {"k": "warn", "label": "Little text"})
    return res
