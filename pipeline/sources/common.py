"""Helpers shared by the connectors: polite HTTP, entities of a project, HTML -> text, dates."""
import datetime as dt
import html as htmlmod
import re
import time

from pipeline import config
from pipeline.acquisition import politeness
from pipeline.acquisition.scraper import iso_date  # noqa: F401  (re-exported for the connectors)

TAG = re.compile(r"<[^>]+>")
WS = re.compile(r"\s+")


def strip_html(s):
    """'<p>Great <b>shoes</b></p>' -> 'Great shoes'"""
    s = re.sub(r"<br\s*/?>|</p>", " ", s or "", flags=re.I)
    return WS.sub(" ", htmlmod.unescape(TAG.sub(" ", s))).strip()


def entities(project):
    """[(name, [aliases], is_company)] for the expert's company and every competitor."""
    out = []
    c = project.get("company") or {}
    if c.get("name"):
        out.append((c["name"], [a for a in c.get("aliases", []) if a], True))
    for comp in project.get("competitors", []):
        out.append((comp["name"], [a for a in comp.get("aliases", []) if a], False))
    return out


def since(days):
    return dt.datetime.utcnow() - dt.timedelta(days=days)


def get_json(url, params=None, headers=None, timeout=None, delay=None, check_robots=False):
    """GET an API endpoint (APIs are not crawled pages: robots.txt is not checked, but the
    per-domain delay still applies). Returns the decoded JSON, or None on any problem."""
    if delay:
        time.sleep(delay)
    r = politeness.polite_get(url, check_robots=check_robots, params=params, headers=headers or {},
                              timeout=timeout or config.REQUEST_TIMEOUT + 8)
    if r is None or r.status_code != 200:
        return None
    try:
        return r.json()
    except ValueError:
        return None


def first_match(text, names):
    """The first name (case-insensitive, whole word) found in text, else None."""
    low = (text or "").lower()
    for n in names:
        if re.search(r"(?<!\w)" + re.escape(n.lower()) + r"(?!\w)", low):
            return n
    return None


def lang_code(value):
    """'English' / 'en-US' / 'fra' -> 'en' / 'en' / 'fr' (None if unknown)."""
    v = (value or "").lower()
    if v.startswith(("en", "eng")):
        return "en"
    if v.startswith(("fr", "fre", "fra")):
        return "fr"
    return v[:2] or None


def doc(source_type, platform, fmt, **fields):
    """A raw text record (the orchestrator adds record_id, project_id, run_id, fetched_at)."""
    rec = {"source_type": source_type, "platform": platform, "format": fmt}
    rec.update({k: (str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v)
                for k, v in fields.items() if v is not None})
    return rec


def metric(source, entity, name, date, value, unit="", label=None):
    """A raw numeric observation (a point of a time series)."""
    return {"source": source, "entity": entity, "metric": name, "date": str(date)[:10],
            "value": None if value is None else str(value), "unit": unit, "label": label}
