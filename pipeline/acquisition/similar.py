"""Repeated blocks on a page: product cards, article teasers (idea taken from Scrapling's find_similar).

A listing page shows the same "card" many times: same HTML shape, different content. Given ONE element,
its look-alikes are the elements that
  1. sit at the same depth in the page tree,
  2. have the same tag, the same parent tag and the same grandparent tag,
  3. have attributes that look alike (class names, attribute names): similarity >= THRESHOLD.
The attribute similarity is the average of two Jaccard indexes (shared / total):
    J(class tokens) and J(attribute names)          href / src / id are ignored: they change every time.

Products without structured data: we look for the texts that look like a price (12,99 € / $120 / 450 MAD),
climb from each price to the smallest ancestor that has look-alikes (= the card), then read every card:
name = heading / link text / image alt, price = the price text, old price = <del>/<s>, link = first <a href>.
"""
import re
from urllib.parse import urljoin

THRESHOLD = 0.4
IGNORED_ATTRS = {"href", "src", "srcset", "id", "alt", "title", "style", "data-id", "data-product-id"}
CURRENCY = r"(?:€|\$|£|¥|₹|MAD|DH|Dhs?|EUR|USD|GBP|CHF|CAD|AED|SAR|TND|DZD|XOF|F\s?CFA)"
NUMBER = r"\d{1,3}(?:[\s  .,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRICE_RE = re.compile(rf"(?:{CURRENCY}\s?({NUMBER})(?![\d.,])(?!\s?(?:million|billion|milliard|bn|mn|[mbk]\b))"
                      rf"|({NUMBER})\s?{CURRENCY})", re.I)          # "$12 million" is a figure, not a price
MAX_CARD_CHARS = 600            # a product card is short; an article section is not
CUR_RE = re.compile(CURRENCY, re.I)
CUR_CODE = {"€": "EUR", "$": "USD", "£": "GBP", "¥": "JPY", "₹": "INR", "dh": "MAD", "dhs": "MAD", "mad": "MAD"}
WS = re.compile(r"\s+")
NOT_A_NAME = re.compile(r"^(sale|regular|unit|old|new|our)?\s*(price|prix|from|à partir de|dès|add to (cart|bag)|"
                        r"ajouter au panier|buy now|acheter|shop now|quick (view|add)|sold out|épuisé|in stock|"
                        r"en stock|out of stock|sale|promo|new|nouveau|-?\d+\s?%.*)$", re.I)
PRICE_CLASS = re.compile(r"price|prix|amount|money|currency", re.I)
MIN_CARDS = 3


def _depth(el):
    return sum(1 for _ in el.parents)


def _sig(el):
    p = el.parent
    g = p.parent if p is not None else None
    return el.name, getattr(p, "name", None), getattr(g, "name", None)


def _classes(el):
    c = el.get("class") or []
    return set(c if isinstance(c, list) else str(c).split())


def _jaccard(a, b):
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def similarity(a, b):
    """0..1: how much two elements look alike (attributes only, not the text)."""
    ka = {k for k in a.attrs if k not in IGNORED_ATTRS}
    kb = {k for k in b.attrs if k not in IGNORED_ATTRS}
    return (_jaccard(_classes(a), _classes(b)) + _jaccard(ka, kb)) / 2


def find_similar(el, soup, threshold=THRESHOLD):
    """The elements of the page that look like el (el itself excluded)."""
    sig, depth = _sig(el), _depth(el)
    out = []
    for other in soup.find_all(el.name):
        if other is el or _sig(other) != sig or _depth(other) != depth:
            continue
        if similarity(el, other) >= threshold:
            out.append(other)
    return out


def _to_number(raw):
    s = WS.sub("", raw).replace(" ", "").replace(" ", "")
    if "," in s and "." in s:                      # 1.299,00 or 1,299.00: the last one is the decimal mark
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if len(s.split(",")[-1]) <= 2 else s.replace(",", "")
    elif s.count(".") > 1 or (s.count(".") == 1 and len(s.split(".")[-1]) == 3):
        s = s.replace(".", "")
    try:
        n = float(s)
        return n if 0 < n < 1_000_000 else None
    except ValueError:
        return None


def find_price(text):
    """(price, currency) of the first price-looking text, or (None, None)."""
    m = PRICE_RE.search(text or "")
    if not m:
        return None, None
    n = _to_number(m.group(1) or m.group(2))
    c = CUR_RE.search(m.group(0))
    cur = c.group(0).strip() if c else None
    return n, (CUR_CODE.get(cur.lower(), cur.upper()) if cur else None)


def _price_nodes(soup, limit=200):
    nodes = []
    for s in soup.find_all(string=PRICE_RE):
        p = s.parent
        if p is None or p.name in ("script", "style", "noscript", "title", "option"):
            continue
        if len(s) > 80:                # a sentence that mentions a price, not a price label
            continue
        nodes.append(p)
        if len(nodes) >= limit:
            break
    return nodes


def valid_card(el):
    """A product card is short, shows a picture or a link, and is not in the menu, header or footer."""
    if el.name in ("tr", "td", "th", "tbody", "thead", "table", "dd", "dt", "dl"):
        return False
    if len(el.get_text(" ", strip=True)) > MAX_CARD_CHARS:
        return False
    if el.find(["img", "a", "picture"]) is None and el.find_parent("a") is None:
        return False
    return el.find_parent(["footer", "nav", "header"]) is None


def _card_of(node, soup, max_up=7):
    """Smallest ancestor of a price that has >= 2 look-alikes and a name. Returns (card, look-alikes)."""
    el = node
    for _ in range(max_up):
        el = el.parent
        if el is None or el.name in ("body", "html", "[document]"):
            return None, []
        if el.name in ("span", "strong", "b", "em", "small", "p", "del", "s", "ins"):
            continue
        if PRICE_CLASS.search(" ".join(_classes(el))):      # a price wrapper, not the product card
            continue
        if len(el.get_text(" ", strip=True)) > MAX_CARD_CHARS:
            return None, []                                  # climbing further only makes it longer
        if el.name in ("tr", "td", "th", "tbody", "thead", "table", "dd", "dt", "dl"):
            return None, []                                  # a table of figures, not a shop listing
        if el.find(["img", "a", "picture"]) is None and el.find_parent("a") is None:
            continue                                         # a product card shows a picture or a link
        if el.find_parent(["footer", "nav", "header"]) is not None:
            return None, []                                  # menus and footers are not listings
        sims = [x for x in find_similar(el, soup) if valid_card(x)]
        if len(sims) >= MIN_CARDS - 1 and _name_of(el):
            return el, sims
    return None, []


BADGE = re.compile(r"^(added to (cart|bag)|final sale|best ?sellers?|limited( edition)?|low stock|only \d+ left|"
                   r"new arrivals?|online only|exclusive|free (shipping|delivery|returns)|top rated|trending|"
                   r"\d+ colou?rs?|more colou?rs?|see (all|more)|view (all|more|details)|select options?|final few|last chance)$", re.I)
PROMO = re.compile(r"(\d+\s?% off|up to \d+|free (shipping|delivery)|\bspend\b|\bearn\b|\bcoupon\b|\bpromo code|"
                   r"sign up|subscribe|gift card|\bsave \d|livraison gratuite|jusqu'à)", re.I)


def _ok_name(t):
    if not (2 < len(t) < 200) or PRICE_RE.search(t) or NOT_A_NAME.match(t) or BADGE.match(t):
        return False
    return not (t.isupper() and len(t.split()) <= 3)        # "FINAL SALE", "NEW": a badge, not a name


def _name_of(card):
    for tag in card.find_all(["h2", "h3", "h4", "h5", "h1"]):
        t = WS.sub(" ", tag.get_text(" ", strip=True))
        if _ok_name(t):
            return t
    for piece in card.stripped_strings:            # single text pieces, not whole blocks
        t = WS.sub(" ", piece)
        if 3 < len(t) < 160 and _ok_name(t):
            return t
    img = card.find("img", alt=True)
    if img and 2 < len(img["alt"]) < 200:
        return img["alt"].strip()
    return None


def read_card(card, base_url):
    name = _name_of(card)
    old_tag = card.find(["del", "s", "strike"])
    old, _ = find_price(old_tag.get_text(" ", strip=True)) if old_tag else (None, None)
    text = card.get_text(" ", strip=True)
    if old_tag:                                   # the current price is the one NOT struck out
        text = text.replace(old_tag.get_text(" ", strip=True), " ")
    price, cur = find_price(text)
    if not name or price is None or PROMO.search(name):     # a promotion banner, not a product
        return None
    a = card.find("a", href=True) or card.find_parent("a", href=True)
    if a is None:                 # the link is next to the card: climb while every link goes to ONE page
        el = card
        for _ in range(3):
            el = el.parent
            if el is None:
                break
            hrefs = {x["href"] for x in el.find_all("a", href=True)}
            if len(hrefs) > 1:
                break
            if hrefs:
                a = el.find("a", href=True)
                break
    return {"product_name": name[:200], "price": str(price),
            "old_price": str(old) if old and old > price else None, "currency": cur,
            "link": urljoin(base_url, a["href"]) if a else None,
            "text": WS.sub(" ", card.get_text(" ", strip=True))[:1500]}


def card_signature(card):
    """What we remember of a card to find it again on the next update (adaptive.py)."""
    return {"tag": card.name, "classes": sorted(_classes(card)),
            "parent": getattr(card.parent, "name", None),
            "attrs": sorted(k for k in card.attrs if k not in IGNORED_ATTRS)}


def cards_by_signature(soup, sig, threshold=THRESHOLD):
    """Every element that looks like a remembered card."""
    want_cls, want_attrs = set(sig.get("classes") or []), set(sig.get("attrs") or [])
    out = []
    for el in soup.find_all(sig["tag"]):
        if getattr(el.parent, "name", None) != sig.get("parent"):
            continue
        ka = {k for k in el.attrs if k not in IGNORED_ATTRS}
        if (_jaccard(_classes(el), want_cls) + _jaccard(ka, want_attrs)) / 2 >= threshold:
            out.append(el)
    return out


def listing_products(soup, base_url, remembered=None, limit=60):
    """Products of a listing page without structured data. Returns (products, card signature or None)."""
    cards, sig = [], None
    if remembered:                                # adaptive: the card shape seen on this site last time
        cards = [c for c in cards_by_signature(soup, remembered) if valid_card(c)]
        sig = remembered if len(cards) >= MIN_CARDS else None
        cards = cards if sig else []
    if not cards:
        best = []
        for node in _price_nodes(soup):
            card, sims = _card_of(node, soup)
            if card is not None and len(sims) + 1 > len(best):
                best = [card] + sims
            if len(best) >= 8:
                break
        cards = best
        sig = card_signature(cards[0]) if cards else None
    out, seen = [], set()
    for c in cards:
        p = read_card(c, base_url)
        if p and (p["product_name"].lower(), p["price"]) not in seen:
            seen.add((p["product_name"].lower(), p["price"]))
            out.append(p)
        if len(out) >= limit:
            break
    if len({p["product_name"].lower() for p in out}) < MIN_CARDS:   # not a real listing
        return [], None
    return out, sig
