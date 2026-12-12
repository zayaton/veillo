"""SEC EDGAR: the official filings of companies listed in the United States (JSON + XBRL, no key).

    1. https://www.sec.gov/files/company_tickers.json      name -> CIK (the SEC's company id)
    2. https://data.sec.gov/submissions/CIK0001828480.json  latest filings: 8-K (major event),
                                                            10-Q / 10-K (quarterly / annual report)...
    3. https://data.sec.gov/api/xbrl/companyfacts/CIK...    every number of every report, tagged with
                                                            the XBRL taxonomy (us-gaap or ifrs-full)

From (3) we keep the REVENUE and the NET INCOME per fiscal year and per quarter: real financial
figures to compare with the competitors. Private companies (e.g. Decathlon) are simply not found.
The SEC asks for a descriptive User-Agent and at most 10 requests per second.
"""
import datetime as dt
import os
import re

import warnings

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from pipeline import config
from pipeline.acquisition import politeness
from pipeline.sources.common import doc, entities, get_json, metric

SUFFIX = {"inc", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "ag", "sa", "nv",
          "se", "holding", "holdings", "group", "the", "llc", "lp", "incorporated", "brands", "international"}
FORMS = {"8-K": "Current report (major event)", "6-K": "Current report of a foreign issuer",
         "10-Q": "Quarterly report", "10-K": "Annual report", "20-F": "Annual report of a foreign issuer",
         "40-F": "Annual report (Canada)", "S-1": "Registration statement (IPO)",
         "DEF 14A": "Proxy statement (shareholder meeting)"}
ITEMS_8K = {"1.01": "entry into a material agreement", "1.02": "termination of a material agreement",
            "2.01": "completion of an acquisition or disposal", "2.02": "results of operations and financial condition",
            "2.05": "costs of exit or restructuring", "2.06": "material impairments",
            "5.02": "departure or appointment of directors or officers", "5.07": "shareholder vote",
            "7.01": "Regulation FD disclosure", "8.01": "other events", "9.01": "financial statements and exhibits",
            "3.01": "delisting notice", "1.05": "material cybersecurity incident"}
REVENUE = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet",
           "Revenue", "RevenueFromContractsWithCustomers"]
NET_INCOME = ["NetIncomeLoss", "ProfitLoss"]
_tickers = None
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)   # filings mix XHTML and XML


def _headers():
    return {"User-Agent": os.environ.get("SEC_USER_AGENT") or config.USER_AGENT,
            "Accept": "application/json"}


def _norm(name):
    words = re.findall(r"[a-z0-9]+", (name or "").lower())
    return " ".join(w for w in words if w not in SUFFIX)


def find_cik(names):
    global _tickers
    if _tickers is None:
        _tickers = get_json("https://www.sec.gov/files/company_tickers.json", headers=_headers()) or {}
    wanted = {_norm(n) for n in names if _norm(n)}
    for row in _tickers.values():
        if _norm(row.get("title")) in wanted:
            return int(row["cik_str"]), row.get("title"), row.get("ticker")
    return None


def _days(a, b):
    try:
        return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days
    except (TypeError, ValueError):
        return 0


def financials(facts, entity):
    """Revenue + net income per fiscal year and per quarter, from the XBRL company facts."""
    out = []
    for metric_name, concepts in (("revenue", REVENUE), ("net_income", NET_INCOME)):
        for taxonomy in ("us-gaap", "ifrs-full"):
            series = {}
            for concept in concepts:
                units = (facts.get(taxonomy, {}).get(concept) or {}).get("units") or {}
                for unit, rows in units.items():
                    for r in rows:
                        length = _days(r.get("start"), r.get("end"))
                        period = "year" if 330 <= length <= 400 else "quarter" if 80 <= length <= 100 else None
                        if not period or r.get("form") not in ("10-K", "10-Q", "20-F", "40-F", "6-K"):
                            continue
                        key = (period, r["end"])
                        if key not in series or r.get("filed", "") > series[key][2]:
                            series[key] = (r["val"], unit, r.get("filed", ""))
            if series:
                for (period, end), (val, unit, _) in sorted(series.items())[-40:]:
                    out.append(metric("sec_edgar", entity, f"{metric_name}_{period}", end, val, unit,
                                      f"{taxonomy}:{metric_name}"))
                break   # this taxonomy had the concept: do not mix both
    return out


def _filing_text(url):
    r = politeness.polite_get(url, check_robots=False, headers=_headers(), timeout=25)
    if r is None or r.status_code != 200:
        return None
    soup = BeautifulSoup(r.text[:3_000_000], "lxml")
    for t in soup(["script", "style", "ix:header"]):
        t.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))[:20_000]


def collect(project, ctx):
    cutoff = (dt.date.today() - dt.timedelta(days=ctx.get("days", 183))).isoformat()
    docs, metrics = [], []
    for name, aliases, _ in entities(project):
        hit = find_cik([name] + aliases)
        if not hit:
            ctx["log"](f"Official figures: {name} is not listed in the US")
            continue
        cik, title, ticker = hit
        cik10 = f"{cik:010d}"
        facts = get_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json", headers=_headers(), timeout=40)
        fin = financials((facts or {}).get("facts", {}), name)
        metrics += fin
        sub = get_json(f"https://data.sec.gov/submissions/CIK{cik10}.json", headers=_headers(), timeout=30) or {}
        recent = (sub.get("filings") or {}).get("recent") or {}
        n_docs, fetched = 0, 0
        for i, form in enumerate(recent.get("form", [])):
            filed = recent["filingDate"][i]
            if form not in FORMS or filed < cutoff:
                continue
            acc = recent["accessionNumber"][i].replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{recent['primaryDocument'][i]}"
            items = [x.strip() for x in (recent.get("items", [""] * (i + 1))[i] or "").split(",") if x.strip()]
            what = "; ".join(ITEMS_8K.get(x, f"item {x}") for x in items)
            title_txt = f"{title} ({ticker}) · {form} · {FORMS[form]}" + (f": {what}" if what else "")
            text = f"{title_txt}. Filed with the SEC on {filed}. {recent['primaryDocDescription'][i] or ''}"
            if form in ("8-K", "6-K") and fetched < 4:        # short documents: read their full text
                body = _filing_text(url)
                fetched += 1
                if body:
                    text = title_txt + ". " + body
            docs.append(doc("filing", "sec_edgar", "html" if form in ("8-K", "6-K") else "json", url=url,
                            title=title_txt[:300], text=text, published_at=filed + "T00:00:00",
                            news_source="SEC EDGAR", domain="www.sec.gov", owner=name, lang_hint="en"))
            n_docs += 1
            if n_docs >= 25:
                break
        ctx["log"](f"Official figures: {title} ({ticker}): {n_docs} reports, {len(fin)} financial figures")
    return {"docs": docs, "metrics": metrics}
