"""What to do when a plain HTTP request is not enough: sites built with JavaScript, and shops.

A plain GET returns the HTML the server sends. Modern sites (React, Next.js, Vue...) often send an
almost empty page and build the content in the browser with JavaScript. Three fallbacks, from the
cheapest to the most expensive, all using only what the site publishes to every visitor:

  1. EMBEDDED DATA. The data is often already in the page as JSON, for the JavaScript to use:
     <script id="__NEXT_DATA__" type="application/json">  (Next.js)
     window.__NUXT__ / __INITIAL_STATE__ / __APOLLO_STATE__ (Nuxt, Redux, Apollo)
     We walk that JSON and keep the objects that look like products (a name + a price).
  2. SHOP CATALOGUE. Shopify stores (Allbirds...) publish their catalogue at /products.json:
     names, prices, "compare at" prices (= the price before a discount), product types.
  3. HEADLESS BROWSER. Playwright opens the page in a real Chromium without a window, lets the
     JavaScript run, then gives us the final HTML. Slow (2-5 s a page), so only for pages where the
     plain HTML has almost no text, and at most RENDER_PER_SITE pages per site.
     While the page loads, the browser also RECORDS the JSON answers of the site's own API (the
     XHR / fetch calls the JavaScript makes, as Scrapling's record_requests): prices and stock often come
     from there. Images, fonts, videos and ad / tracking scripts are not downloaded (faster).

We never hide who we are or get around a refusal: robots.txt, the delay between two requests and
our User-Agent stay the same. A site that answers with an anti-bot challenge is reported as
"blocks automated reading" and skipped (blocked_reason).
"""
import json
import os
import re
import threading
from urllib.parse import urlparse

from pipeline import config
from pipeline.acquisition import politeness

os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/opt/playwright")   # where the Dockerfile installs Chromium
RENDER_PER_SITE = 5
_render_slots = threading.Semaphore(2)     # at most 2 browsers at the same time (RAM)
STATE_RE = re.compile(r"window\.(__NUXT__|__INITIAL_STATE__|__APOLLO_STATE__|__PRELOADED_STATE__)\s*=\s*(\{.*?\})\s*;?\s*</script>",
                      re.S)
PRICE_KEYS = ("price", "salePrice", "currentPrice", "finalPrice", "amount", "priceValue", "minPrice")
OLD_KEYS = ("compareAtPrice", "compare_at_price", "listPrice", "originalPrice", "regularPrice", "msrp", "wasPrice",
            "fullPrice", "strikethroughPrice")
NAME_KEYS = ("name", "title", "productName", "displayName")
AD_HOSTS = re.compile(r"(doubleclick|googlesyndication|googletagmanager|google-analytics|googleadservices|"
                      r"facebook\.net|connect\.facebook|hotjar|criteo|taboola|outbrain|adsystem|adnxs|"
                      r"scorecardresearch|quantserve|segment\.(io|com)|mixpanel|clarity\.ms|tiktok\.com/i18n|"
                      r"snap\.licdn|bat\.bing|pinimg|yandex\.ru/metrika)", re.I)
MAX_CAPTURED = 25


# ------------------------------------------------------------------------------- 0. blocked?
def blocked_reason(resp):
    """None if the page was served normally, else a short reason for the expert."""
    if resp is None:
        return None
    head = (resp.text or "")[:6000].lower() if resp.status_code in (401, 403, 429, 503) else ""
    if resp.status_code in (401, 403, 429, 503):
        if "cf-ray" in resp.headers or "just a moment" in head or "cloudflare" in head:
            return "is protected by Cloudflare against automated reading"
        if "captcha" in head or "datadome" in head or "perimeterx" in head or "akamai" in head:
            return "asks for a CAPTCHA (protection against automated reading)"
        if resp.status_code == 429:
            return "asked us to slow down (too many requests)"
        return "refuses automated reading"
    return None


# ------------------------------------------------------------------------------- 1. embedded JSON
def _num(v):
    if isinstance(v, dict):
        for k in ("amount", "value", "price", "centAmount"):
            if k in v:
                n = _num(v[k])
                return n / 100 if (n is not None and k == "centAmount") else n
        return None
    try:
        n = float(str(v).replace(",", ".").replace(" ", ""))
        return n if 0 < n < 1_000_000 else None
    except (TypeError, ValueError):
        return None


def _as_product(d):
    name = next((d[k] for k in NAME_KEYS if isinstance(d.get(k), str) and 2 < len(d[k]) < 200), None)
    if not name:
        return None
    price = next((_num(d[k]) for k in PRICE_KEYS if k in d and _num(d[k]) is not None), None)
    if price is None and isinstance(d.get("priceRange"), dict):
        price = _num(d["priceRange"].get("minVariantPrice") or d["priceRange"].get("min"))
    if price is None:
        return None
    old = next((_num(d[k]) for k in OLD_KEYS if k in d and _num(d[k]) is not None), None)
    cur = d.get("currency") or d.get("currencyCode") or d.get("priceCurrency")
    if not cur and isinstance(d.get("price"), dict):
        cur = d["price"].get("currency") or d["price"].get("currencyCode")
    desc = d.get("description") or d.get("shortDescription") or ""
    return {"product_name": name.strip()[:200], "price": str(price),
            "old_price": str(old) if old and old > price else None,
            "currency": cur if isinstance(cur, str) else None,
            "text": " ".join(x for x in [name, str(desc)[:2000]] if x)}


def _walk(o, out, depth=0):
    if depth > 14 or len(out) >= 60:
        return
    if isinstance(o, dict):
        p = _as_product(o)
        if p:
            out.append(p)
        for v in o.values():
            if isinstance(v, (dict, list)):
                _walk(v, out, depth + 1)
    elif isinstance(o, list):
        for v in o[:300]:
            _walk(v, out, depth + 1)


def embedded_json(soup, html):
    """Every JSON blob the page carries for its own JavaScript."""
    blobs = []
    for tag in soup.find_all("script", type=lambda t: t and t.lower() in ("application/json",)):
        if tag.get("id") == "__NEXT_DATA__" or len(tag.string or "") > 200:
            try:
                blobs.append(json.loads(tag.string or ""))
            except ValueError:
                pass
    for m in STATE_RE.finditer(html[:3_000_000]):
        try:
            blobs.append(json.loads(m.group(2)))
        except ValueError:
            pass
    return blobs


def embedded_products(soup, html, extra_blobs=()):
    """Products found in the page's JSON, and in the API answers recorded by the browser (extra_blobs)."""
    out = []
    for blob in list(embedded_json(soup, html)) + list(extra_blobs):
        _walk(blob, out)
    seen, uniq = set(), []
    for p in out:
        k = (p["product_name"].lower(), p["price"])
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq[:40]


def is_shopify(resp):
    return resp is not None and ("x-shopid" in resp.headers or "shopify" in resp.headers.get("powered-by", "").lower()
                                 or "cdn.shopify.com" in (resp.text or "")[:200_000])


# ------------------------------------------------------------------------------- 2. Shopify
def shopify_products(site_url, limit=120):
    """Public catalogue of a Shopify store: /products.json (+ /meta.json for the currency)."""
    p = urlparse(site_url)
    base = f"{p.scheme}://{p.netloc}"
    r = politeness.polite_get(f"{base}/products.json?limit=250")
    if r is None or r.status_code != 200:
        return []
    try:
        items = r.json().get("products") or []
    except ValueError:
        return []
    currency = None
    m = politeness.polite_get(f"{base}/meta.json")
    if m is not None and m.status_code == 200:
        try:
            currency = m.json().get("currency")
        except ValueError:
            pass
    out = []
    for it in items[:limit]:
        variants = it.get("variants") or []
        prices = [_num(v.get("price")) for v in variants if _num(v.get("price"))]
        if not prices:
            continue
        price = min(prices)
        olds = [_num(v.get("compare_at_price")) for v in variants if _num(v.get("compare_at_price"))]
        old = max(olds) if olds else None
        body = re.sub(r"<[^>]+>", " ", it.get("body_html") or "")
        out.append({"product_name": (it.get("title") or "")[:200], "price": str(price),
                    "old_price": str(old) if old and old > price else None, "currency": currency,
                    "url": f"{base}/products/{it.get('handle')}",
                    "published_at": it.get("published_at") or it.get("updated_at"),
                    "text": " ".join(x for x in [it.get("title"), it.get("product_type"), it.get("vendor"),
                                                 re.sub(r"\s+", " ", body)[:2000]] if x)})
    return out


# ------------------------------------------------------------------------------- 3. headless browser
def playwright_available():
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def render(url, timeout_s=20, captured=None):
    """Final HTML of a page after its JavaScript ran, or None. Same robots.txt, delay and User-Agent.
    captured (optional list) receives the JSON answers the page loaded from its API."""
    if not playwright_available() or not politeness.allowed(url):
        return None
    from playwright.sync_api import sync_playwright
    politeness.wait_turn(url)
    with _render_slots:
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
                try:
                    page = browser.new_page(user_agent=config.USER_AGENT, locale="en-US")
                    # images, fonts, videos and ads / trackers are useless for text: not downloaded
                    def _filter(r):
                        try:   # requests still in flight when the page closes would raise: ignore them
                            if (r.request.resource_type in ("image", "media", "font")
                                    or AD_HOSTS.search(r.request.url)):
                                r.abort()
                            else:
                                r.continue_()
                        except Exception:
                            pass
                    page.route("**/*", _filter)

                    def _record(resp):       # the site's own API answers (XHR / fetch) in JSON
                        try:
                            if (captured is None or len(captured) >= MAX_CAPTURED
                                    or resp.request.resource_type not in ("xhr", "fetch")
                                    or "json" not in (resp.headers.get("content-type") or "")
                                    or resp.status != 200 or AD_HOSTS.search(resp.url)):
                                return
                            body = resp.body()
                            if len(body) < 2_000_000:
                                captured.append(json.loads(body))
                        except Exception:
                            pass
                    page.on("response", _record)
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)
                    if resp is not None and resp.status >= 400:
                        return None
                    try:
                        page.wait_for_load_state("networkidle", timeout=4000)
                    except Exception:
                        pass
                    html = page.content()
                    try:
                        page.remove_listener("response", _record)
                        page.unroute_all(behavior="ignoreErrors")
                    except Exception:
                        pass
                    return html
                finally:
                    browser.close()
        except Exception:
            return None
