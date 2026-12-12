"""URL suggestions from Wikipedia / Wikidata (public APIs, no scraping).

For each entity (the expert's company and each competitor):
  1. Wikipedia search API  -> the best matching article
  2. pageprops             -> its Wikidata id (e.g. Q312)
  3. Wikidata entity       -> property P856 = official website, P17 = country
The article itself is suggested too (a good neutral description of the company).
"""
import requests

from pipeline import config

HEADERS = {"User-Agent": config.USER_AGENT}
TIMEOUT = 10


def _wiki_api(lang, params):
    params = dict(params, format="json", formatversion=2)
    r = requests.get(f"https://{lang}.wikipedia.org/w/api.php", params=params,
                     headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def find_article(name, lang="en", hint=""):
    """Returns (title, url, wikidata_id) of the best article, or None."""
    q = f"{name} {hint}".strip()
    data = _wiki_api(lang, {"action": "query", "list": "search", "srsearch": q, "srlimit": 3})
    hits = data.get("query", {}).get("search", [])
    if not hits:
        return None
    # keep only a hit whose title contains the name ("Go Sport" must not become "Sport")
    norm = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())
    hit = next((h for h in hits if norm(name) in norm(h["title"])), None)
    if hit is None:
        return None
    title = hit["title"]
    props = _wiki_api(lang, {"action": "query", "prop": "pageprops|info", "inprop": "url",
                             "titles": title})
    page = props["query"]["pages"][0]
    return {"title": title, "url": page.get("fullurl"),
            "wikidata": page.get("pageprops", {}).get("wikibase_item")}


def wikidata_facts(qid):
    r = requests.get("https://www.wikidata.org/wiki/Special:EntityData/%s.json" % qid,
                     headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    ent = r.json()["entities"][qid]
    claims = ent.get("claims", {})

    def values(prop):
        out = []
        for c in claims.get(prop, []):
            v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
            if v is not None:
                out.append(v)
        return out

    desc = ent.get("descriptions", {})
    return {"websites": [v for v in values("P856") if isinstance(v, str)],
            "description": (desc.get("en") or desc.get("fr") or {}).get("value")}


def suggest_for_entity(name, role, languages=("en",), domain_hint=""):
    """Suggestions for one entity. role = 'company' | 'competitor'."""
    out = []
    seen = set()
    for lang in languages:
        try:
            art = find_article(name, lang, domain_hint)
        except Exception:
            art = None
        if not art:
            continue
        facts = {}
        if art.get("wikidata"):
            try:
                facts = wikidata_facts(art["wikidata"])
            except Exception:
                facts = {}
        for site in facts.get("websites", [])[:2]:
            if site not in seen:
                seen.add(site)
                out.append({"url": site, "owner": name, "kind": "official site",
                            "why": f"Official website of {name} (Wikidata P856)",
                            "source": "wikidata", "selected": True})
        if art.get("url") and art["url"] not in seen:
            seen.add(art["url"])
            out.append({"url": art["url"], "owner": name, "kind": "encyclopedia",
                        "why": f"Wikipedia article '{art['title']}' ({lang})"
                               + (f": {facts['description']}" if facts.get("description") else ""),
                        "source": "wikipedia", "selected": role == "competitor"})
        if facts.get("websites"):
            break   # official site found, no need to try the other language
    return out


def suggest(project):
    """All suggestions for a project (company first, then competitors)."""
    langs = [l for l in project.get("languages", ["en"]) if l in ("en", "fr")] or ["en"]
    hint = project.get("domain", "")
    out = []
    company = project.get("company", {}).get("name")
    if company:
        out += suggest_for_entity(company, "company", langs, hint)
    for comp in project.get("competitors", []):
        out += suggest_for_entity(comp["name"], "competitor", langs, hint)
    return out
