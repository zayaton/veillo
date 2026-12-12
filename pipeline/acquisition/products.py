"""Products and prices from shop pages, read from schema.org structured data.

Most shops embed machine-readable product data for Google Shopping:
    <script type="application/ld+json">{"@type": "Product", "name": "...",
        "offers": {"@type": "Offer", "price": "299.99", "priceCurrency": "EUR"}}</script>
Reading it is far more reliable than guessing prices in the HTML.
'Was/now' prices: priceSpecification (ListPrice / StrikethroughPrice) or <del>/<s> tags.
Listing pages put many products in an ItemList (scraper.json_ld_items goes down into it).
Shops that build prices with JavaScript: see rendering.py (headless browser, embedded JSON, Shopify).
"""
import re

from pipeline.acquisition.scraper import json_ld_items, ld_types, meta

PRICE_RE = re.compile(r"\d[\d\s.,  ]*")


def _first(v):
    return v[0] if isinstance(v, list) and v else v


def _offer_prices(offers):
    """Returns (price, old_price, currency) from an offers object."""
    offers = _first(offers)
    if not isinstance(offers, dict):
        return None, None, None
    price = offers.get("price")
    if price in (None, ""):          # AggregateOffer: a price range, we keep the lowest
        price = offers.get("lowPrice")
    currency = offers.get("priceCurrency")
    old = None
    spec = offers.get("priceSpecification")
    for s in (spec if isinstance(spec, list) else [spec]):
        if isinstance(s, dict):
            if price is None and s.get("price") is not None:
                price = s.get("price")
                currency = currency or s.get("priceCurrency")
            pt = str(s.get("priceType", "")).lower()
            if "listprice" in pt or "strikethrough" in pt or "msrp" in pt:
                old = s.get("price")
    return price, old, currency


def extract_products(soup, url):
    products, seen = [], set()
    items = json_ld_items(soup)
    single = sum(1 for i in items if "product" in ld_types(i)) == 1
    for item in items:
        if "product" not in ld_types(item) and "productgroup" not in ld_types(item):
            continue
        name = item.get("name")
        price, old, currency = _offer_prices(item.get("offers"))
        if not name or price in (None, "") or (str(name).lower(), str(price)) in seen:
            continue
        seen.add((str(name).lower(), str(price)))
        if old is None and single:     # a struck-out price on the page belongs to THE product
            dele = soup.find(["del", "s"])
            if dele and PRICE_RE.search(dele.get_text()):
                old = PRICE_RE.search(dele.get_text()).group(0)
        desc = item.get("description") or ""
        brand = item.get("brand")
        brand = brand.get("name") if isinstance(brand, dict) else brand
        products.append({"product_name": str(name).strip()[:200], "price": str(price),
                         "old_price": str(old) if old is not None else None,
                         "currency": currency,
                         "text": " ".join(x for x in [str(name), str(brand or ""), str(desc)] if x)[:3000]})
    if not products:
        # fallback: OpenGraph product tags
        price = meta(soup, "product:price:amount", "og:price:amount")
        if price:
            products.append({"product_name": (meta(soup, "og:title") or "")[:200], "price": price,
                             "old_price": None,
                             "currency": meta(soup, "product:price:currency", "og:price:currency"),
                             "text": meta(soup, "og:description") or meta(soup, "og:title") or ""})
    return products


def looks_like_shop(soup):
    if any("product" in ld_types(i) or "offer" in ld_types(i) for i in json_ld_items(soup)):
        return True
    return bool(meta(soup, "product:price:amount", "og:price:amount"))
