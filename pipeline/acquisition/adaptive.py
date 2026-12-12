"""Adaptive scraping: remember where the content is on each site, find it again after a redesign
(idea taken from Scrapling's "adaptive" mode).

The first time we read a site we FIND its main content block (scraper.main_text: <article>, <main> or the
densest block) and its product card (similar.py). We store a FINGERPRINT of these elements in MongoDB
(collection site_memory), one document per site:
    tag, id, class names, attribute names, the path of tags from <body> to the element, a text sample.

Next update, we look for the element with the same fingerprint instead of guessing again. A site that
changed its HTML (new class names, one more wrapper <div>) still matches: every candidate gets a score

    score = 0.20 * same tag + 0.25 * class similarity + 0.10 * same id + 0.20 * similarity of the tag paths
          + 0.10 * Jaccard(attribute names) + 0.15 * similarity of the first 120 characters of text
    (class similarity = the best of Jaccard and the difflib ratio of the class strings, so a renamed
     class like "content" -> "content-area" still counts; difflib ratio = 2 * matching chars / total chars)

and the best candidate above MIN_SCORE wins. Below that, the site really changed: we guess again and
store the new fingerprint.
"""
from difflib import SequenceMatcher

MIN_SCORE = 0.55
IGNORED = {"href", "src", "srcset", "style", "alt", "title"}


def _classes(el):
    c = el.get("class") or []
    return set(c if isinstance(c, list) else str(c).split())


def _path(el):
    out = []
    for p in el.parents:
        if p.name in ("body", "html", "[document]", None):
            break
        out.append(p.name)
    return list(reversed(out))


def _jac(a, b):
    a, b = set(a), set(b)
    return 1.0 if not a and not b else len(a & b) / len(a | b)


def fingerprint(el):
    return {"tag": el.name, "id": el.get("id"), "classes": sorted(_classes(el)),
            "attrs": sorted(k for k in el.attrs if k not in IGNORED), "path": _path(el),
            "text": el.get_text(" ", strip=True)[:120]}


def _ratio(a, b):
    return SequenceMatcher(None, a, b).ratio() if (a or b) else 1.0


def score(el, fp):
    cls, want = _classes(el), fp.get("classes") or []
    s = 0.20 * (el.name == fp["tag"])
    s += 0.25 * max(_jac(cls, want), _ratio(" ".join(sorted(cls)), " ".join(want)))
    s += 0.10 * (bool(fp.get("id")) and el.get("id") == fp.get("id"))
    s += 0.20 * _ratio(_path(el), fp.get("path") or [])
    s += 0.10 * _jac({k for k in el.attrs if k not in IGNORED}, fp.get("attrs") or [])
    s += 0.15 * _ratio(el.get_text(" ", strip=True)[:120], fp.get("text") or "")
    return s


def relocate(soup, fp, tags=("div", "section", "article", "main")):
    """The element of the page that best matches a fingerprint, or None."""
    if not fp:
        return None
    if fp.get("id"):
        hit = soup.find(fp["tag"], id=fp["id"])
        if hit is not None:
            return hit
    best, best_s = None, MIN_SCORE
    for el in soup.find_all(list({fp["tag"], *tags})):
        s = score(el, fp)
        if s > best_s:
            best, best_s = el, s
    return best


# ---------------------------------------------------------------- storage (one document per site)
def load(site):
    try:
        from storage import mongo
        return mongo.db()["site_memory"].find_one({"_id": site}, {"_id": 0}) or {}
    except Exception:          # no database (tests, url checker): no memory, we just guess
        return {}


def save(site, memory):
    if not memory:
        return
    try:
        from storage import mongo
        mongo.db()["site_memory"].update_one({"_id": site}, {"$set": dict(memory, updated_at=mongo.now())},
                                             upsert=True)
    except Exception:
        pass
