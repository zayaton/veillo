"""GDELT DOC 2.0 API: the world's online news, monitored by the GDELT Project (JSON, no key).

    http://api.gdeltproject.org/api/v2/doc/doc?query="Saucony" sourcelang:english
         &mode=artlist&format=json&maxrecords=75&timespan=3m&sort=datedesc

Each article comes with its publisher's COUNTRY (sourcecountry) and language: this is what the
world map of the dashboard is built from. GDELT keeps the last 3 months and asks for at most one
request every 5 seconds, so we wait 5.5 s between two queries.
Limitation: GDELT gives the title only (no article body), like Google News RSS.
"""
import time

from pipeline.sources.common import doc, entities, get_json, lang_code

API = "http://api.gdeltproject.org/api/v2/doc/doc"
LANGS = {"en": "english", "fr": "french"}
WAIT = 5.5


def _date(seen):
    """'20261203T101500Z' -> '2026-12-03T10:15:00'"""
    s = seen or ""
    if len(s) < 15:
        return None
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}T{s[9:11]}:{s[11:13]}:{s[13:15]}"


def collect(project, ctx):
    days = min(ctx.get("days", 90), 90)
    langs = [LANGS[l] for l in project.get("languages", ["en", "fr"]) if l in LANGS]
    lang_filter = ("(" + " OR ".join(f"sourcelang:{l}" for l in langs) + ")") if len(langs) > 1 else \
        (f"sourcelang:{langs[0]}" if langs else "")
    out, seen = [], set()
    for i, (name, aliases, _) in enumerate(entities(project)):
        names = [name] + aliases[:2]
        q = "(" + " OR ".join(f'"{n}"' for n in names) + ")" if len(names) > 1 else f'"{name}"'
        params = {"query": f"{q} {lang_filter}".strip(), "mode": "artlist", "format": "json",
                  "maxrecords": 75, "timespan": f"{days}d", "sort": "datedesc"}
        data = get_json(API, params=params, delay=WAIT if i else 0, timeout=40)
        if data is None:            # 429 or timeout: one more try after a longer pause
            time.sleep(WAIT * 2)
            data = get_json(API, params=params, timeout=40)
        arts = (data or {}).get("articles") or []
        for a in arts:
            url = a.get("url")
            if not url or url in seen:
                continue
            seen.add(url)
            title = (a.get("title") or "").strip()
            out.append(doc("news", "gdelt", "json", url=url, title=title, text=title,
                           published_at=_date(a.get("seendate")), news_source=a.get("domain"),
                           domain=a.get("domain"), country=a.get("sourcecountry") or None,
                           lang_hint=lang_code(a.get("language")), query=params["query"]))
        ctx["log"](f"World press: {len(arts)} articles about {name}")
    return {"docs": out, "metrics": []}
