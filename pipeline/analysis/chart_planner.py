"""STAGE 5: the goal-driven charts ("Insights"), planned by an LLM (Groq), computed by us.

Every expert has a different goal, so a fixed set of charts cannot answer all of them. This stage:

    1. builds a MENU of every chart our results can feed (dataset x chart type), with a compact
       summary of the real numbers of this run;
    2. sends the menu + the expert's goal to an LLM on Groq, which answers in strict JSON:
       which charts answer the goal, in which order, with a title and an explanation each,
       plus an overall summary and recommendations;
    3. VALIDATES the answer in code: unknown datasets/types are dropped, at most 2 charts of the
       same type, at least 6 different types (missing ones are added automatically);
    4. saves the plan in MongoDB (results table "chart_plan").

The LLM never produces a number shown in a chart: the website rebuilds every chart from the
results tables computed by Spark job 2 (build_chart below). "The LLM plans, Spark computes."
If Groq is unreachable or over quota, a fixed plan is used, so the dashboard always works.
"""
import datetime as dt
import json
import os
import re
import time

import requests

from storage import mongo
from storage.schemas import REGION_LABELS, TOPICS

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_CHARTS = 10      # charts on the Insights page
MIN_TYPES = 6        # at least this many different chart types
MAX_PER_TYPE = 2     # never more than 2 charts of the same type

SENT_COLORS = {"positive": "#128A6C", "neutral": "#C3C7D0", "negative": "#CF3B2B"}
PALETTE = ["#2347D9", "#12A27E", "#E0912B", "#8A5CD6", "#D9475A", "#5D6B7E", "#2BA9C9", "#B08A2E"]

# What each chart type is for (sent to the LLM so it picks the right one).
CHART_TYPES = {
    "donut": "parts of a whole (shares that add up to 100%)",
    "polar": "parts of a whole when the sizes differ a lot",
    "bar_h": "ranking: one number per item, sorted",
    "diverging": "signed values around zero (above/below average, positive/negative)",
    "stacked_100": "composition of each item in % (e.g. positive/neutral/negative per competitor)",
    "line": "evolution over time of one measure, one line per entity",
    "area": "evolution over time of volumes, stacked to show the total and who drives it",
    "heatmap": "a grid entity x category coloured by a value (strengths and weaknesses at a glance)",
    "radar": "profile of each entity across 4-8 categories",
    "bubble": "positioning map: 2 measures on the axes, a 3rd as the bubble size",
    "scatter": "relation between 2 measures for many items (e.g. products)",
    "range": "lowest / typical / highest price of each brand",
    "dumbbell": "before vs after, or us vs them, for the same item",
    "histogram": "distribution of a measure (how many items in each band)",
    "treemap": "many items sized by volume (sources, keywords)",
    "table": "the exact numbers when precision matters more than shape",
}


# =============================================================================== helpers
def _num(v, d=2):
    try:
        return None if v is None else round(float(v), d)
    except (TypeError, ValueError):
        return None


def _op(v):
    """Opinion for people: the -1..+1 sentiment shown as a balance from -100 to +100 (0 = neutral)."""
    return None if v is None else int(round(100 * float(v)))


def _ctx_colors(entities):
    return {e: PALETTE[i % len(PALETTE)] for i, e in enumerate(entities)}


def _cat(labels, values, unit="", decimals=0, colors=None, series_name=None):
    return {"shape": "cat", "labels": labels, "unit": unit, "decimals": decimals,
            "series": [{"name": series_name or "", "values": values, "colors": colors}]}


def _week_label(w):
    try:
        return dt.date.fromisoformat(str(w)[:10]).strftime("%d %b")
    except ValueError:
        return str(w)[:10]


def _matrix(rows, cols, cells, unit="", decimals=2, scale="signed"):
    return {"shape": "matrix", "rows": rows, "cols": cols, "cells": cells, "unit": unit,
            "decimals": decimals, "scale": scale}


# =============================================================================== datasets
# Each builder returns the data of ONE chart for the requested type, or None when this run
# does not have enough data for it (the chart is then simply not offered / not drawn).

def ds_sov_share(R, C, ctype, entity):
    sov = sorted(R.get("share_of_voice") or [], key=lambda r: -(r.get("share") or 0))
    if len(sov) < 2:
        return None
    labels = [r["entity"] for r in sov]
    return _cat(labels, [_num(100 * (r["share"] or 0), 1) for r in sov], "%", 1,
                [C["colors"].get(e, "#8A8FA0") for e in labels], "Share of the conversation")


def ds_mentions(R, C, ctype, entity):
    sov = sorted(R.get("share_of_voice") or [], key=lambda r: -(r.get("mentions") or 0))
    if len(sov) < 2:
        return None
    labels = [r["entity"] for r in sov]
    return _cat(labels, [r["mentions"] for r in sov], " mentions", 0,
                [C["colors"].get(e, "#8A8FA0") for e in labels], "Articles and posts")


def ds_sentiment_split(R, C, ctype, entity):
    sov = [r for r in (R.get("share_of_voice") or []) if r.get("mentions")]
    if len(sov) < 2:
        return None
    sov.sort(key=lambda r: -(r.get("net_sentiment") or 0))
    return {"shape": "cat", "labels": [r["entity"] for r in sov], "unit": "%", "decimals": 0,
            "series": [{"name": k, "color": SENT_COLORS[k],
                        "values": [_num(100 * r[k] / r["mentions"], 1) for r in sov]}
                       for k in ("positive", "neutral", "negative")]}


def ds_net_sentiment(R, C, ctype, entity):
    sov = [r for r in (R.get("share_of_voice") or []) if r.get("net_sentiment") is not None]
    if len(sov) < 2:
        return None
    sov.sort(key=lambda r: -r["net_sentiment"])
    return _cat([r["entity"] for r in sov], [_op(r["net_sentiment"]) for r in sov], "", 0,
                None, "Opinion balance (-100 negative … +100 positive)")


def ds_positioning(R, C, ctype, entity):
    sov = [r for r in (R.get("share_of_voice") or []) if r.get("net_sentiment") is not None]
    if len(sov) < 2:
        return None
    biggest = max(r["mentions"] for r in sov) or 1
    return {"shape": "xy", "x_label": "Share of the conversation (%)", "y_label": "Opinion balance (-100 … +100)",
            "x_unit": "%", "y_unit": "", "x_decimals": 1, "y_decimals": 0, "r_label": "articles and posts",
            "points": [{"label": r["entity"], "x": _num(100 * r["share"], 1), "y": _op(r["net_sentiment"]),
                        "r": 6 + 18 * (r["mentions"] / biggest) ** 0.5, "size": r["mentions"],
                        "color": C["colors"].get(r["entity"], "#8A8FA0")} for r in sov]}


def _timeseries(R, C, field, unit, decimals):
    rows = R.get("sentiment_timeline") or []
    weeks = sorted({str(r["week"])[:10] for r in rows})
    if len(weeks) < 3:
        return None
    by = {}
    for r in rows:
        by.setdefault(r["entity"], {})[str(r["week"])[:10]] = r.get(field)
    series = []
    for e in C["entities"]:
        if e not in by:
            continue
        vals = [by[e].get(w) for w in weeks]
        if field == "mentions":
            vals = [v or 0 for v in vals]
        conv = _op if field.endswith("sentiment") else (lambda v: _num(v, decimals))
        series.append({"name": e, "color": C["colors"].get(e, "#8A8FA0"), "values": [conv(v) for v in vals]})
    if not series:
        return None
    return {"shape": "time", "labels": [_week_label(w) for w in weeks], "unit": unit,
            "decimals": decimals, "series": series}


def ds_mentions_weekly(R, C, ctype, entity):
    return _timeseries(R, C, "mentions", "", 0)


def ds_sentiment_weekly(R, C, ctype, entity):
    return _timeseries(R, C, "rolling_sentiment", "", 0)


def ds_price_trend(R, C, ctype, entity):
    """Price history: median price per entity at each collection day (continuous storage)."""
    rows = R.get("price_trend") or []
    days = sorted({str(r["day"])[:10] for r in rows})
    if len(days) < 2:
        return None
    by = {}
    for r in rows:
        by.setdefault(r["entity"], {})[str(r["day"])[:10]] = r.get("median_price")
    series = [{"name": e, "color": C["colors"].get(e, "#8A8FA0"),
               "values": [_num(by[e].get(d)) for d in days]} for e in C["entities"] if e in by]
    if not series:
        return None
    return {"shape": "time", "labels": [_week_label(d) for d in days], "unit": "", "decimals": 2,
            "series": series}


def ds_price_changes(R, C, ctype, entity):
    rows = [r for r in (R.get("price_changes") or []) if r.get("previous_price") and r.get("price")][:10]
    if not rows:
        return None
    return {"shape": "pairs", "labels": [f"{r['product_name'][:30]} ({r['entity']})" for r in rows],
            "unit": f" {rows[0].get('currency') or ''}".rstrip(), "decimals": 2,
            "a": {"name": "Previous collection", "color": "#9AA0AE", "values": [_num(r["previous_price"]) for r in rows]},
            "b": {"name": "Latest collection", "color": "#2347D9", "values": [_num(r["price"]) for r in rows]}}


def ds_momentum(R, C, ctype, entity):
    t = [r for r in (R.get("trends") or []) if r.get("slope") is not None]
    if len(t) < 2:
        return None
    t.sort(key=lambda r: -r["slope"])
    return _cat([r["entity"] for r in t], [_num(r["slope"], 1) for r in t], " /week", 1, None,
                "Extra articles and posts each week (+ = growing)")


_FOREIGN = None


def _foreign_stopwords():
    """Filler words of other languages (Dutch, German...): never shown as a keyword."""
    global _FOREIGN
    if _FOREIGN is None:
        try:
            from nltk.corpus import stopwords
            _FOREIGN = set().union(*(stopwords.words(l) for l in ("dutch", "german", "spanish", "italian", "portuguese")))
        except Exception:
            _FOREIGN = set()
    return _FOREIGN


def ds_rising_keywords(R, C, ctype, entity):
    k = [r for r in (R.get("rising_keywords") or []) if r["keyword"] not in _foreign_stopwords()][:12]
    if len(k) < 3:
        return None
    if ctype == "treemap":
        return {"shape": "tree", "unit": " articles",
                "items": [{"label": r["keyword"], "value": r["count"], "group": ""} for r in k]}
    return _cat([r["keyword"] for r in k], [_num(100 * (r.get("growth") or 0), 0) for r in k], "%", 0,
                None, "Growth vs the month before")


def ds_distinctive_keywords(R, C, ctype, entity):
    e = entity or C["company"]
    k = sorted([r for r in (R.get("distinctive_keywords") or []) if r["entity"] == e],
               key=lambda r: -(r.get("score") or 0))[:10]
    if len(k) < 3:
        return None
    if ctype == "treemap":
        return {"shape": "tree", "unit": "",
                "items": [{"label": r["keyword"], "value": _num(r["score"], 0), "group": e} for r in k]}
    return _cat([r["keyword"] for r in k], [_num(r["score"], 0) for r in k], "", 0,
                [C["colors"].get(e, "#8A8FA0")] * len(k), f"Words typical of {e}")


def ds_aspect_heatmap(R, C, ctype, entity):
    rows = R.get("aspect_matrix") or []
    tot = {}
    for r in rows:
        tot[r["aspect"]] = tot.get(r["aspect"], 0) + (r.get("docs") or 0)
    cols = sorted(tot, key=lambda a: -tot[a])[:10]
    ents = [e for e in C["entities"] if any(r["entity"] == e and r["aspect"] in cols for r in rows)]
    if len(ents) < 2 or len(cols) < 3:
        return None
    cells = [{"row": r["entity"], "col": r["aspect"], "v": _op(r["avg_sentiment"]), "n": r["docs"]}
             for r in rows if r["aspect"] in cols and r["entity"] in ents]
    return _matrix(ents, cols, cells, "", 0, "signed")


def ds_aspect_entity(R, C, ctype, entity):
    e = entity or C["company"]
    rows = sorted([r for r in (R.get("aspect_matrix") or []) if r["entity"] == e],
                  key=lambda r: -(r.get("docs") or 0))[:10]
    if len(rows) < 3:
        return None
    rows.sort(key=lambda r: -(r["avg_sentiment"] or 0))
    return _cat([r["aspect"] for r in rows], [_op(r["avg_sentiment"]) for r in rows], "", 0, None,
                f"What people like and dislike about {e}")


def _topic_label(t):
    """Base topics: first word of their label. A project's own topics are already labels."""
    return TOPICS.get(t, t).split(" ")[0] if t in TOPICS else t


def ds_topic_mix(R, C, ctype, entity):
    rows = R.get("topics") or []
    topics = sorted({r["topic"] for r in rows})
    ents = [e for e in C["entities"] if any(r["entity"] == e for r in rows)]
    if len(topics) < 3 or len(ents) < 2:
        return None
    val = {(r["entity"], r["topic"]): r["docs"] for r in rows}
    if ctype == "heatmap":
        cells = [{"row": e, "col": _topic_label(t), "v": val.get((e, t), 0), "n": val.get((e, t), 0)}
                 for e in ents for t in topics]
        return _matrix(ents, [_topic_label(t) for t in topics], cells, " docs", 0, "volume")
    if ctype == "stacked_100":
        totals = {e: sum(val.get((e, t), 0) for t in topics) or 1 for e in ents}
        return {"shape": "cat", "labels": ents, "unit": "%", "decimals": 0,
                "series": [{"name": _topic_label(t), "color": PALETTE[(i + 1) % len(PALETTE)],
                            "values": [_num(100 * val.get((e, t), 0) / totals[e], 1) for e in ents]}
                           for i, t in enumerate(topics)]}
    return {"shape": "cat", "labels": [_topic_label(t) for t in topics], "unit": " docs", "decimals": 0,
            "series": [{"name": e, "color": C["colors"].get(e, "#8A8FA0"),
                        "values": [val.get((e, t), 0) for t in topics]} for e in ents]}


def ds_topic_sentiment(R, C, ctype, entity):
    rows = R.get("topics") or []
    topics = sorted({r["topic"] for r in rows})
    ents = [e for e in C["entities"] if any(r["entity"] == e for r in rows)]
    if len(topics) < 3 or len(ents) < 2:
        return None
    cells = [{"row": r["entity"], "col": _topic_label(r["topic"]), "v": _op(r["avg_sentiment"]),
              "n": r["docs"]} for r in rows if r["entity"] in ents]
    return _matrix(ents, [_topic_label(t) for t in topics], cells, "", 0, "signed")


def ds_topic_profile(R, C, ctype, entity):
    e = entity or C["company"]
    rows = sorted([r for r in (R.get("topics") or []) if r["entity"] == e], key=lambda r: -r["docs"])
    if len(rows) < 3:
        return None
    return _cat([_topic_label(r["topic"]) for r in rows], [r["docs"] for r in rows], " docs", 0,
                [PALETTE[(i + 1) % len(PALETTE)] for i in range(len(rows))], f"What {e} is talked about for")


def _prices(R):
    p = [r for r in (R.get("prices") or []) if r.get("price") is not None]
    if not p:
        return [], ""
    cur = {}
    for r in p:
        cur[r.get("currency") or ""] = cur.get(r.get("currency") or "", 0) + 1
    main = max(cur, key=cur.get)
    return [r for r in p if (r.get("currency") or "") == main], main


def ds_price_range(R, C, ctype, entity):
    p, cur = _prices(R)
    by = {}
    for r in p:
        by.setdefault(r["entity"], []).append(r["price"])
    ents = [e for e in C["entities"] if e in by]
    if len(ents) < 2:
        return None

    def med(v):
        v = sorted(v)
        n = len(v)
        return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2
    return {"shape": "range", "labels": ents, "unit": f" {cur}".rstrip(), "decimals": 0,
            "low": [min(by[e]) for e in ents], "mid": [_num(med(by[e])) for e in ents],
            "high": [max(by[e]) for e in ents], "n": [len(by[e]) for e in ents],
            "colors": [C["colors"].get(e, "#8A8FA0") for e in ents]}


def ds_price_index(R, C, ctype, entity):
    pi = [r for r in (R.get("price_index") or []) if r.get("index_vs_company") is not None]
    if len(pi) < 2:
        return None
    pi.sort(key=lambda r: -r["index_vs_company"])
    return _cat([r["entity"] for r in pi], [_num(r["index_vs_company"] - 100, 1) for r in pi], "%", 1,
                None, f"Median price vs {C['company']} (%)")


def ds_value_map(R, C, ctype, entity):
    """Value for money: how expensive each brand is (x) vs what people think of it (y).

    Crosses two tables Spark job 2 already computed: price_index (typical price, the company = 100)
    and share_of_voice (opinion balance, bubble = how much each brand is talked about).
    Top-left = cheaper and well liked; bottom-right = more expensive and less liked."""
    pi = {r["entity"]: r for r in (R.get("price_index") or []) if r.get("index_vs_company") is not None}
    sov = {r["entity"]: r for r in (R.get("share_of_voice") or []) if r.get("net_sentiment") is not None}
    ents = [e for e in C["entities"] if e in pi and e in sov]
    if len(ents) < 2:
        return None
    biggest = max(sov[e]["mentions"] for e in ents) or 1
    return {"shape": "xy", "x_label": f"Typical price ({C['company']} = 100)", "y_label": "Opinion balance (-100 … +100)",
            "x_unit": "", "y_unit": "", "x_decimals": 0, "y_decimals": 0, "r_label": "articles and posts",
            "points": [{"label": e, "x": _num(pi[e]["index_vs_company"], 0), "y": _op(sov[e]["net_sentiment"]),
                        "r": 6 + 18 * (sov[e]["mentions"] / biggest) ** 0.5, "size": sov[e]["mentions"],
                        "products": pi[e].get("products"), "color": C["colors"].get(e, "#8A8FA0")} for e in ents]}


def ds_price_discount(R, C, ctype, entity):
    p, cur = _prices(R)
    p = [r for r in p if r.get("discount_pct")]
    if len(p) < 3:
        return None
    return {"shape": "xy", "x_label": f"Price ({cur})", "y_label": "Discount (%)", "x_unit": f" {cur}",
            "y_unit": "%", "x_decimals": 0, "y_decimals": 0,
            "points": [{"label": r["product_name"][:40], "x": r["price"], "y": r["discount_pct"],
                        "group": r["entity"], "color": C["colors"].get(r["entity"], "#8A8FA0")} for r in p]}


def ds_price_distribution(R, C, ctype, entity):
    p, cur = _prices(R)
    if len(p) < 8:
        return None
    lo, hi = min(r["price"] for r in p), max(r["price"] for r in p)
    if hi <= lo:
        return None
    n = 6
    step = (hi - lo) / n
    edges = [lo + i * step for i in range(n + 1)]
    labels = [f"{edges[i]:.0f}–{edges[i + 1]:.0f}" for i in range(n)]
    ents = [e for e in C["entities"] if any(r["entity"] == e for r in p)]
    series = []
    for e in ents:
        counts = [0] * n
        for r in p:
            if r["entity"] == e:
                counts[min(n - 1, int((r["price"] - lo) / step))] += 1
        series.append({"name": e, "color": C["colors"].get(e, "#8A8FA0"), "values": counts})
    return {"shape": "cat", "labels": labels, "unit": " products", "decimals": 0, "series": series,
            "x_label": f"Price band ({cur})"}


def ds_price_matches(R, C, ctype, entity):
    m = (R.get("price_matches") or [])[:10]
    if len(m) < 2:
        return None
    return {"shape": "pairs", "labels": [f"{r['company_product'][:28]} vs {r['entity']}" for r in m],
            "unit": "", "decimals": 2,
            "a": {"name": C["company"], "color": C["colors"].get(C["company"], "#2347D9"),
                  "values": [r["company_price"] for r in m]},
            "b": {"name": "Competitor", "color": "#E0912B", "values": [r["competitor_price"] for r in m]}}


def ds_price_drops(R, C, ctype, entity):
    p, cur = _prices(R)
    p = sorted([r for r in p if r.get("old_price") and r["old_price"] > r["price"]],
               key=lambda r: -(r.get("discount_pct") or 0))[:10]
    if len(p) < 2:
        return None
    return {"shape": "pairs", "labels": [f"{r['product_name'][:30]} ({r['entity']})" for r in p],
            "unit": f" {cur}".rstrip(), "decimals": 2,
            "a": {"name": "Was", "color": "#9AA0AE", "values": [r["old_price"] for r in p]},
            "b": {"name": "Now", "color": "#CF3B2B", "values": [r["price"] for r in p]}}


def ds_sources(R, C, ctype, entity):
    s = R.get("sources") or []
    if len(s) < 3:
        return None
    if ctype == "treemap":
        return {"shape": "tree", "unit": " docs",
                "items": [{"label": r["domain"], "value": r["docs"], "group": r["source_type"]}
                          for r in s[:25]]}
    s = s[:12]
    return _cat([r["domain"] for r in s], [r["docs"] for r in s], " docs", 0, None, "Articles and posts")


def ds_source_types(R, C, ctype, entity):
    k = (R.get("kpis") or [{}])[0]
    parts = [(n, k.get(f) or 0) for n, f in (("News", "news"), ("Web pages", "pages"), ("Products", "products"))]
    parts = [x for x in parts if x[1]]
    if len(parts) < 2:
        return None
    return _cat([x[0] for x in parts], [x[1] for x in parts], " docs", 0,
                ["#2347D9", "#12A27E", "#E0912B"][:len(parts)], "Articles and posts")


def ds_languages(R, C, ctype, entity):
    by = (R.get("kpis") or [{}])[0].get("by_lang") or {}
    if len(by) < 2:
        return None
    return _cat([l.upper() for l in by], list(by.values()), " docs", 0, ["#2347D9", "#12A27E"], "Articles and posts")


PLAT_LABELS = {"website": "Websites", "google_news": "Google News", "site_rss": "Sites' RSS", "expert_rss": "Your news feeds", "gdelt": "GDELT",
               "youtube": "YouTube", "reddit": "Reddit", "mastodon": "Mastodon", "bluesky": "Bluesky",
               "telegram": "Telegram", "hackernews": "Hacker News", "lemmy": "Lemmy", "sec_edgar": "SEC EDGAR",
               "file": "Uploaded files", "x": "X", "facebook": "Facebook", "instagram": "Instagram",
               "tiktok": "TikTok", "linkedin": "LinkedIn"}


def ds_channels(R, C, ctype, entity):
    """Documents per platform (websites, Google News, GDELT, YouTube, Reddit, Mastodon...)."""
    by = {}
    for r in R.get("source_mix") or []:
        by[r["platform"]] = by.get(r["platform"], 0) + (r["docs"] or 0)
    if len(by) < 3:
        return None
    items = sorted(by.items(), key=lambda x: -x[1])
    if ctype == "treemap":
        return {"shape": "tree", "unit": " docs",
                "items": [{"label": PLAT_LABELS.get(p, p), "value": n, "group": "channel"} for p, n in items]}
    return _cat([PLAT_LABELS.get(p, p) for p, _ in items], [n for _, n in items], " docs", 0, None, "Articles and posts")


def ds_social_reach(R, C, ctype, entity):
    """Social posts per entity, one series per platform (stacked composition)."""
    rows = R.get("social") or []
    plats = sorted({r["platform"] for r in rows})
    ents = [e for e in C["entities"] if any(r["entity"] == e for r in rows)]
    if len(ents) < 2 or not plats:
        return None
    if ctype == "heatmap":
        cells = [[next((r["posts"] for r in rows if r["entity"] == e and r["platform"] == p), 0) for p in plats] for e in ents]
        return _matrix(ents, [PLAT_LABELS.get(p, p) for p in plats], cells, " posts", 0, "count")
    colors = ["#2347D9", "#12A27E", "#E0912B", "#8A5CD6", "#D9475A", "#5D6B7E", "#2BA9C9", "#B08A2E"]
    tot = {e: sum(r["posts"] or 0 for r in rows if r["entity"] == e) or 1 for e in ents}
    return {"shape": "cat", "labels": ents, "unit": "%", "decimals": 0,
            "series": [{"name": PLAT_LABELS.get(p, p), "color": colors[i % len(colors)],
                        "values": [_num(100 * next((r["posts"] for r in rows if r["entity"] == e and r["platform"] == p), 0)
                                        / tot[e], 1) for e in ents]}
                       for i, p in enumerate(plats)]}


def ds_social_sentiment(R, C, ctype, entity):
    """Average sentiment of social posts per entity (all platforms)."""
    agg = {}
    for r in R.get("social") or []:
        a = agg.setdefault(r["entity"], [0, 0.0])
        a[0] += r["posts"] or 0
        a[1] += (r["avg_sentiment"] or 0) * (r["posts"] or 0)
    ents = [e for e in C["entities"] if agg.get(e, [0])[0] >= 3]
    if len(ents) < 2:
        return None
    return _cat(ents, [_op(agg[e][1] / agg[e][0]) for e in ents], "", 0,
                [C["colors"].get(e, "#8A8FA0") for e in ents], "Opinion on social media")


def ds_countries(R, C, ctype, entity):
    """Articles per publisher country (GDELT)."""
    rows = (R.get("countries") or [])[:12]
    if len(rows) < 3:
        return None
    if ctype == "treemap":
        return {"shape": "tree", "unit": " articles",
                "items": [{"label": r["country"], "value": r["docs"], "group": r.get("top_entity") or "-"} for r in rows]}
    return _cat([r["country"] for r in rows], [r["docs"] for r in rows], " articles", 0, None, "Articles")


def ds_public_interest(R, C, ctype, entity):
    """Wikipedia pageviews per week per entity (public interest)."""
    rows = [r for r in R.get("metric_series") or [] if r["metric"] == "pageviews"]
    if not rows:
        return None
    weekly = {}
    for r in rows:
        d = dt.date.fromisoformat(str(r["date"])[:10])
        wk = (d - dt.timedelta(days=d.weekday())).isoformat()
        weekly.setdefault(r["entity"], {}).setdefault(wk, 0)
        weekly[r["entity"]][wk] += r["value"] or 0
    weeks = sorted({w for v in weekly.values() for w in v})[-26:]
    if len(weeks) < 4:
        return None
    series = [{"name": e, "color": C["colors"].get(e, "#8A8FA0"), "values": [_num(weekly[e].get(w), 0) for w in weeks]}
              for e in C["entities"] if e in weekly]
    return {"shape": "time", "labels": [_week_label(w) for w in weeks], "unit": " views", "decimals": 0, "series": series}


def ds_interest_change(R, C, ctype, entity):
    """Change of public interest: last 30 days vs the 30 days before, in %."""
    rows = [r for r in R.get("metric_summary") or [] if r["metric"] == "pageviews" and r.get("change_pct") is not None]
    if len(rows) < 2:
        return None
    rows.sort(key=lambda r: -r["change_pct"])
    return _cat([r["entity"] for r in rows], [_num(r["change_pct"], 1) for r in rows], "%", 1,
                [C["colors"].get(r["entity"], "#8A8FA0") for r in rows], "Change in public interest")


def ds_revenue(R, C, ctype, entity):
    """Official revenue per fiscal year (SEC EDGAR)."""
    rows = [r for r in R.get("financials") or [] if r["metric"] == "revenue_year"]
    if not rows:
        return None
    years = sorted({str(r["period_end"])[:4] for r in rows})[-6:]
    ents = [e for e in C["entities"] if any(r["entity"] == e for r in rows)]
    unit = rows[0].get("unit") or ""
    return {"shape": "time", "labels": [f"FY {y}" for y in years], "unit": f" {unit}", "decimals": 0,
            "series": [{"name": e, "color": C["colors"].get(e, "#8A8FA0"),
                        "values": [next((r["value"] for r in rows if r["entity"] == e and str(r["period_end"])[:4] == y), None)
                                   for y in years]} for e in ents]}


# id -> (description for the LLM, allowed chart types, builder, needs an entity?)
DATASETS = {
    "sov_share": ("Share of the conversation: % of all articles and posts that talk about each brand", ["donut", "bar_h", "polar"], ds_sov_share, False),
    "mentions": ("Number of articles and posts that talk about each brand", ["bar_h", "polar"], ds_mentions, False),
    "sentiment_split": ("% of positive / neutral / negative articles and posts per brand", ["stacked_100"], ds_sentiment_split, False),
    "net_sentiment": ("Opinion balance per brand, from -100 (all negative) to +100 (all positive), 0 = neutral", ["diverging", "bar_h"], ds_net_sentiment, False),
    "positioning": ("Positioning map: share of the conversation (x) vs opinion balance -100..+100 (y), bubble = articles and posts", ["bubble", "scatter"], ds_positioning, False),
    "mentions_weekly": ("Articles and posts per week, per brand", ["line", "area"], ds_mentions_weekly, False),
    "sentiment_weekly": ("Opinion balance (-100..+100) week by week per brand, smoothed over 4 weeks", ["line"], ds_sentiment_weekly, False),
    "momentum": ("How fast each brand's weekly number of articles and posts is growing (+) or shrinking (-)", ["diverging", "bar_h"], ds_momentum, False),
    "rising_keywords": ("Keywords growing fastest in the last 30 days (growth %, count)", ["bar_h", "treemap"], ds_rising_keywords, False),
    "distinctive_keywords": ("Words people use most for one brand and not the others", ["bar_h", "treemap"], ds_distinctive_keywords, True),
    "aspect_heatmap": ("Opinion balance (-100..+100) of each brand on what people talk about (comfort, price, delivery...)", ["heatmap"], ds_aspect_heatmap, False),
    "aspect_entity": ("What people like and dislike about one brand, opinion balance -100..+100", ["diverging", "bar_h"], ds_aspect_entity, True),
    "topic_mix": ("Number of articles and posts per subject (pricing, product, market...) per brand", ["radar", "stacked_100", "heatmap"], ds_topic_mix, False),
    "topic_sentiment": ("Opinion balance (-100..+100) per topic per brand", ["heatmap"], ds_topic_sentiment, False),
    "topic_profile": ("The subjects one brand is talked about for", ["polar", "donut"], ds_topic_profile, True),
    "price_range": ("Lowest / typical / highest product price per brand", ["range"], ds_price_range, False),
    "price_index": ("Typical price of each brand compared with yours (% above or below)", ["diverging", "bar_h"], ds_price_index, False),
    "value_map": ("Value for money: typical price of each brand (yours = 100) vs its opinion balance -100..+100, bubble = articles and posts", ["bubble", "scatter"], ds_value_map, False),
    "price_discount": ("Products: price vs discount %", ["scatter"], ds_price_discount, False),
    "price_distribution": ("How many products in each price band, per brand", ["histogram"], ds_price_distribution, False),
    "price_matches": ("Similar products: the company's price vs the competitor's price", ["dumbbell"], ds_price_matches, False),
    "price_drops": ("Biggest price drops: was price vs now price", ["dumbbell"], ds_price_drops, False),
    "price_trend": ("Price history: typical product price per brand at each update", ["line"], ds_price_trend, False),
    "price_changes": ("Price history: products whose price changed since the previous collection", ["dumbbell"], ds_price_changes, False),
    "sources": ("The newspapers and websites that talk about the market", ["treemap", "bar_h"], ds_sources, False),
    "source_types": ("Articles and posts per kind of source (news, web pages, products...)", ["donut", "polar"], ds_source_types, False),
    "languages": ("Articles and posts per language", ["donut"], ds_languages, False),
    "channels": ("Articles and posts per channel: websites, Google News, world press, YouTube, Mastodon, PDFs...", ["bar_h", "treemap"], ds_channels, False),
    "social_reach": ("Social media posts about each brand, split by platform", ["stacked_100", "heatmap"], ds_social_reach, False),
    "social_sentiment": ("Opinion balance (-100..+100) of social media posts per brand", ["diverging", "bar_h"], ds_social_sentiment, False),
    "countries": ("News articles per publisher country (GDELT world news)", ["bar_h", "treemap"], ds_countries, False),
    "public_interest": ("Public interest: how many people look each brand up on Wikipedia, per week", ["line", "area"], ds_public_interest, False),
    "interest_change": ("Change of Wikipedia pageviews, last 30 days vs the 30 before (%)", ["diverging", "bar_h"], ds_interest_change, False),
    "revenue": ("Official yearly revenue of listed competitors (SEC filings)", ["line"], ds_revenue, False),
}
for _ds in DATASETS.values():
    _ds[1].append("table")      # every dataset can also be shown as a table of exact numbers

# Used when Groq is unavailable, and to complete a plan that is not diverse enough.
DEFAULT_ORDER = [
    ("sov_share", "donut"), ("positioning", "bubble"), ("sentiment_split", "stacked_100"),
    ("mentions_weekly", "area"), ("channels", "bar_h"), ("social_reach", "stacked_100"),
    ("public_interest", "line"), ("aspect_heatmap", "heatmap"), ("topic_mix", "radar"), ("countries", "treemap"),
    ("price_range", "range"), ("value_map", "bubble"), ("net_sentiment", "diverging"), ("sentiment_weekly", "line"),
    ("rising_keywords", "bar_h"), ("sources", "treemap"), ("price_drops", "dumbbell"),
    ("price_matches", "dumbbell"), ("price_discount", "scatter"), ("price_distribution", "histogram"),
    ("topic_profile", "polar"), ("momentum", "diverging"), ("topic_sentiment", "heatmap"),
    ("distinctive_keywords", "treemap"), ("source_types", "donut"), ("price_index", "bar_h"),
]


def context(project):
    company = (project.get("company") or {}).get("name") or ""
    entities = [company] + [c["name"] for c in project.get("competitors", [])]
    return {"company": company, "entities": entities, "colors": _ctx_colors(entities)}


def to_table(data):
    """Any chart data -> {columns, rows} (the 'table' chart type)."""
    s = data["shape"]
    if s == "cat":
        cols = [data.get("x_label") or ""] + [x["name"] or "Value" for x in data["series"]]
        return {"columns": cols, "rows": [[lab] + [x["values"][i] for x in data["series"]]
                                          for i, lab in enumerate(data["labels"])]}
    if s == "time":
        return {"columns": ["Week"] + [x["name"] for x in data["series"]],
                "rows": [[lab] + [x["values"][i] for x in data["series"]] for i, lab in enumerate(data["labels"])]}
    if s == "xy":
        cols = ["Item", data["x_label"], data["y_label"]] + ([data["r_label"]] if data.get("r_label") else [])
        return {"columns": cols, "rows": [[p["label"], p["x"], p["y"]] + ([p.get("size")] if data.get("r_label") else [])
                                          for p in data["points"]]}
    if s == "matrix":
        val = {(c["row"], c["col"]): c["v"] for c in data["cells"]}
        return {"columns": [""] + data["cols"], "rows": [[r] + [val.get((r, c)) for c in data["cols"]] for r in data["rows"]]}
    if s == "range":
        return {"columns": ["Entity", "Lowest", "Median", "Highest", "Products"],
                "rows": [[lab, data["low"][i], data["mid"][i], data["high"][i], data["n"][i]]
                         for i, lab in enumerate(data["labels"])]}
    if s == "pairs":
        return {"columns": ["Item", data["a"]["name"], data["b"]["name"]],
                "rows": [[lab, data["a"]["values"][i], data["b"]["values"][i]] for i, lab in enumerate(data["labels"])]}
    if s == "tree":
        return {"columns": ["Item", "Group", "Value"], "rows": [[x["label"], x["group"], x["value"]] for x in data["items"]]}
    return {"columns": [], "rows": []}


def build_chart(R, C, dataset, ctype, entity=None):
    """The real numbers of one planned chart, straight from the results tables (or None)."""
    spec = DATASETS.get(dataset)
    if not spec or ctype not in spec[1]:
        return None
    if spec[3] and entity not in C["entities"]:
        entity = C["company"]
    try:
        data = spec[2](R, C, "bar_h" if ctype == "table" else ctype, entity if spec[3] else None)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    if not data:
        return None
    if ctype == "table":
        data = dict(to_table(data), shape="table")
    return data


# =============================================================================== LLM input
def _compact(data, limit=12):
    """A short version of a chart's numbers for the prompt (keeps the prompt small)."""
    s = data["shape"]
    if s == "cat":
        if len(data["series"]) == 1:
            return dict(list(zip(data["labels"], data["series"][0]["values"]))[:limit])
        return {lab: {x["name"]: x["values"][i] for x in data["series"]} for i, lab in enumerate(data["labels"][:limit])}
    if s == "time":
        out = {}
        for x in data["series"]:
            v = [y for y in x["values"] if y is not None]
            if v:
                out[x["name"]] = {"first": v[0], "last": v[-1], "min": min(v), "max": max(v), "weeks": len(v)}
        return out
    if s == "xy":
        return [[p["label"], p["x"], p["y"]] + ([p["size"]] if "size" in p else []) for p in data["points"][:limit]]
    if s == "matrix":
        out = {}
        for c in data["cells"]:
            out.setdefault(c["row"], {})[c["col"]] = c["v"]
        return out
    if s == "range":
        return {lab: {"low": data["low"][i], "median": data["mid"][i], "high": data["high"][i], "products": data["n"][i]}
                for i, lab in enumerate(data["labels"])}
    if s == "pairs":
        return [[lab, data["a"]["values"][i], data["b"]["values"][i]] for i, lab in enumerate(data["labels"][:limit])]
    if s == "tree":
        return [[x["label"], x["value"]] for x in data["items"][:limit]]
    return None


def menu(R, C):
    """Datasets this run can actually draw, with their allowed types and a summary of the numbers."""
    out = []
    for ds_id, (desc, types, _fn, per_entity) in DATASETS.items():
        ok = [t for t in types if build_chart(R, C, ds_id, t) is not None]
        if not ok:
            continue
        sample = build_chart(R, C, ds_id, ok[0])
        item = {"dataset": ds_id, "description": desc, "types": ok, "data": _compact(sample)}
        if per_entity:
            item["entity_required"] = True
            item["entities_with_data"] = [e for e in C["entities"] if build_chart(R, C, ds_id, ok[0], e)]
        out.append(item)
    return out


SYSTEM = """You are a senior competitive-intelligence analyst. An expert from a company created a \
monitoring project. Our Big Data pipeline (crawling, Spark NLP, Spark SQL) has already computed \
the results. Your job: choose the charts that answer the expert's GOAL in depth, and explain them.

Rules:
- Choose {n} charts, ordered from the most to the least useful for the goal. Each chart = one \
dataset from the MENU + one of the types allowed for that dataset.
- Be diverse: use at least 7 different chart types, never the same type more than twice, never \
the same dataset twice with the same type.
- For datasets with "entity_required", set "entity" to one of the entities_with_data (often the \
expert's company or the main threat); otherwise set "entity" to "".
- "title": a finding, not a label, max 70 characters (e.g. "Saucony is the most talked-about brand \
(28%)"), not "Share of voice".
- Prefer charts that show the indicators the expert chose to follow (indicators_chosen_by_the_expert).
- "insight": 2-3 sentences: what the numbers show (quote the exact numbers from the data), what it \
means for the expert's goal, and what to watch or do.
- "summary": 4-6 sentences that directly answer the goal with the most important numbers.
- "recommendations": 3 to 5 concrete actions for the expert's company.
- Use ONLY numbers present in the data below. Never invent a figure. If the data is thin, say so.
- PLAIN LANGUAGE. The reader is a business manager, not an analyst. Short sentences, everyday words, no jargon. Never write: share of voice, sentiment score, net sentiment, momentum, slope, z-score, TF-IDF, aspect, entity, corpus, documents, dataset, standard deviation, regression, polarity, mentions.
  Say instead: "share of the conversation", "opinion" or "how people feel", "positive / negative articles and posts", "is growing / slowing down", "is talked about", "articles and posts".
- Opinion scores go from -1 to +1: NEVER quote them as decimals (no "+0.13"). Translate them into words (below -0.1 = rather negative, -0.1 to 0.1 = neutral, 0.1 to 0.3 = rather positive, above 0.3 = very positive), or quote the % of positive / negative articles when the data has it.
- Round numbers the way people speak: "31%", "about 450 articles", "2.3 billion". No more than one decimal, never more than 2 figures in a title.
- Write in {lang}.
Answer with JSON only."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "recommendations": {"type": "array", "items": {"type": "string"}},
        "charts": {"type": "array", "items": {
            "type": "object",
            "properties": {"dataset": {"type": "string"}, "type": {"type": "string"},
                           "entity": {"type": "string"}, "title": {"type": "string"},
                           "insight": {"type": "string"}},
            "required": ["dataset", "type", "entity", "title", "insight"],
            "additionalProperties": False}},
    },
    "required": ["summary", "recommendations", "charts"],
    "additionalProperties": False,
}


def _goal_language(project):
    text = " ".join([project.get("goal") or "", project.get("domain") or ""]).lower()
    fr = sum(f" {w} " in f" {text} " for w in ("le", "la", "les", "des", "nos", "notre", "et", "du", "pour", "sur"))
    return "French" if fr >= 2 else "English"


def prompt(project, R, C):
    from pipeline.analysis import indicators
    ind_sel = indicators.selected(project)
    ind_labels = {i["id"]: i["label"] for i in indicators.CATALOGUE}
    k = (R.get("kpis") or [{}])[0]
    info = {
        "project": project.get("name"), "domain": project.get("domain"), "goal": project.get("goal"),
        "keywords": project.get("keywords"), "region": REGION_LABELS.get(project.get("region"), project.get("region")),
        "time_range": project.get("time_range"), "expert_company": C["company"],
        "competitors": C["entities"][1:],
        "run_kpis": {f: k.get(f) for f in ("documents", "sources", "news", "pages", "products", "mentions",
                                           "avg_sentiment", "date_min", "date_max")},
        "swot_from_rules": [f"{s['quadrant']}: {s['title']} ({s.get('metric', '')})" for s in R.get("swot") or []],
        "alerts": [a.get("message") for a in R.get("alerts") or []],
        "objectives": project.get("objectives") or [],
        "what_matters_to_the_expert": [p["label"] for p in project.get("priorities") or []],
        "context": project.get("context") or "",
        "indicators_chosen_by_the_expert": [ind_labels.get(s["id"], s["id"]) for s in ind_sel],
    }
    return [
        {"role": "system", "content": SYSTEM.format(n=MAX_CHARTS + 2, lang=_goal_language(project))},
        {"role": "user", "content": "PROJECT\n" + json.dumps(info, ensure_ascii=False, default=str)
            + "\n\nCHART TYPES\n" + json.dumps(CHART_TYPES)
            + "\n\nMENU (only these datasets and types exist)\n" + json.dumps(menu(R, C), ensure_ascii=False, default=str)},
    ]


# =============================================================================== Groq call
class PlannerError(Exception):
    pass


def _models():
    out = [os.environ.get("GROQ_MODEL") or "openai/gpt-oss-120b",
           os.environ.get("GROQ_FALLBACK_MODEL") or "qwen/qwen3.8-27b"]
    return [m for i, m in enumerate(out) if m and m not in out[:i]]


def _parse(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError("no JSON object in the answer")
    return json.loads(m.group(0))


def ask_groq(messages, timeout=90, schema=None, schema_name="chart_plan", required_key="charts",
             reasoning="medium", max_tokens=6000):
    """Calls Groq (OpenAI-compatible API). Tries the main model, then the fallback model.
    Returns (plan_dict, model_used). Raises PlannerError if nothing worked.

    Free tier: about 8 000 tokens per minute for gpt-oss-120b and one plan uses about 7 000,
    so two plans in the same minute hit HTTP 429. Then we wait (Groq says how long, header
    retry-after) when it is short, and otherwise move on to the fallback model."""
    key = (os.environ.get("GROQ_API_KEY") or "").strip()
    if not key:
        raise PlannerError("GROQ_API_KEY is not set in .env")
    errors = []
    for model in _models():
        body = {"model": model, "messages": messages, "temperature": 0.3, "max_completion_tokens": max_tokens,
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": schema_name, "schema": schema or SCHEMA,
                                                    "strict": False}}}
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = reasoning
        for attempt in (1, 2, 3):
            try:
                r = requests.post(GROQ_URL, json=body, timeout=timeout,
                                  headers={"Authorization": f"Bearer {key}"})
                if r.status_code == 400 and body["response_format"]["type"] == "json_schema" and attempt < 3:
                    body["response_format"] = {"type": "json_object"}   # model without structured outputs
                    continue
                if r.status_code == 429 and attempt < 3:
                    try:
                        wait = float(r.headers.get("retry-after") or 99)
                    except ValueError:
                        wait = 99
                    if wait <= 40:
                        time.sleep(wait + 1)
                        continue
                if r.status_code != 200:
                    errors.append(f"{model}: HTTP {r.status_code} {r.text[:200]}")
                    break
                plan = _parse(r.json()["choices"][0]["message"].get("content"))
                if not isinstance(plan.get(required_key), list):
                    raise ValueError(f"no '{required_key}' list")
                return plan, model
            except (requests.RequestException, ValueError, KeyError) as e:
                errors.append(f"{model}: {e}")
                break
    raise PlannerError(" | ".join(errors))


# =============================================================================== validation
def _auto_caption(data):
    """A factual one-liner for charts added by the code (no LLM text for them)."""
    s = data["shape"]
    if s == "cat" and len(data["series"]) == 1:
        pairs = [(lab, v) for lab, v in zip(data["labels"], data["series"][0]["values"]) if v is not None]
        if pairs:
            hi, lo = max(pairs, key=lambda x: x[1]), min(pairs, key=lambda x: x[1])
            u = data.get("unit", "")
            return f"Highest: {hi[0]} ({hi[1]}{u}). Lowest: {lo[0]} ({lo[1]}{u})."
    if s == "range":
        i = min(range(len(data["labels"])), key=lambda j: data["mid"][j])
        return f"Cheapest typical price: {data['labels'][i]} ({data['mid'][i]}{data['unit']})."
    if s == "xy":
        best = max(data["points"], key=lambda p: p["y"])
        return f"Highest {data['y_label'].lower()}: {best['label']} ({best['y']})."
    return "Computed by Spark job 2 from this run's documents."


def validate(raw, R, C):
    """Keeps only charts we can really draw, and enforces the diversity rules."""
    charts, used, per_type = [], set(), {}

    def accept(ds, ct, ent, title, insight, auto=False):
        spec = DATASETS.get(ds)
        if not spec or ct not in spec[1]:
            return False
        ent = (ent if ent in C["entities"] else C["company"]) if spec[3] else ""
        key = (ds, ct, ent)
        if key in used or per_type.get(ct, 0) >= MAX_PER_TYPE or len(charts) >= MAX_CHARTS:
            return False
        if sum(1 for c in charts if c["dataset"] == ds) >= 2:
            return False
        data = build_chart(R, C, ds, ct, ent or None)
        if data is None:
            return False
        used.add(key)
        per_type[ct] = per_type.get(ct, 0) + 1
        charts.append({"dataset": ds, "type": ct, "entity": ent,
                       "title": (title or DATASETS[ds][0])[:110],
                       "insight": insight or _auto_caption(data), "auto": auto})
        return True

    for c in raw.get("charts") or []:
        if isinstance(c, dict):
            accept(str(c.get("dataset", "")).strip(), str(c.get("type", "")).strip(),
                   str(c.get("entity", "")).strip(), str(c.get("title", "")).strip(),
                   str(c.get("insight", "")).strip())
    # not diverse enough? add charts of types not used yet (they make room by replacing the last ones)
    for ds, ct in DEFAULT_ORDER:
        if len(per_type) >= MIN_TYPES:
            break
        if ct in per_type:
            continue
        if len(charts) >= MAX_CHARTS:
            # free a slot: drop the last chart whose type appears twice
            for i in range(len(charts) - 1, -1, -1):
                if per_type[charts[i]["type"]] > 1:
                    per_type[charts[i]["type"]] -= 1
                    used.discard((charts[i]["dataset"], charts[i]["type"], charts[i]["entity"]))
                    charts.pop(i)
                    break
            else:
                break
        accept(ds, ct, "", "", "", auto=True)
    # still room (thin LLM answer)? fill with the default order
    for ds, ct in DEFAULT_ORDER:
        if len(charts) >= MAX_CHARTS:
            break
        accept(ds, ct, "", "", "", auto=True)
    return charts


# =============================================================================== entry points
def fallback_plan(R, C, error=None):
    return {"source": "fallback", "model": None, "generated_at": mongo.now().isoformat(timespec="seconds"),
            "summary": None, "recommendations": [], "error": error, "charts": validate({}, R, C)}


def make_plan(project, R):
    C = context(project)
    try:
        raw, model = ask_groq(prompt(project, R, C))
    except PlannerError as e:
        return fallback_plan(R, C, str(e))
    recos = [str(x).strip() for x in raw.get("recommendations") or [] if str(x).strip()][:5]
    return {"source": "groq", "model": model, "generated_at": mongo.now().isoformat(timespec="seconds"),
            "summary": str(raw.get("summary") or "").strip() or None, "recommendations": recos,
            "error": None, "charts": validate(raw, R, C)}


JARGON = [
    (r"\bmedian prices?\b", "typical price"), (r"\bmedian\b", "typical"),
    (r"\bnet sentiment scores?\b", "opinion"), (r"\bnet sentiment\b", "opinion"), (r"\bsentiment scores?\b", "opinion"),
    (r"\bsentiment\b", "opinion"), (r"\bshare of voice\b", "share of the conversation"),
    (r"\b(coverage |mention )?momentum scores?\b", "growth"), (r"\b(coverage |mention )?momentum\b", "growth"),
    (r"\bmentions\b", "articles and posts"), (r"\bdocuments\b", "articles and posts"),
    (r"\bentities\b", "brands"), (r"\bentity\b", "brand"), (r"\baspects?\b", "subject"),
    (r"\bTF-IDF\b", "typical words"), (r"\bslope\b", "trend"), (r"\bz-?score\b", "spike"),
]


def plain(text):
    """Replaces the analyst words that still slip into the LLM's text (the reader is a manager)."""
    if not isinstance(text, str):
        return text
    for pat, rep in JARGON:
        text = re.sub(pat, lambda m: rep[:1].upper() + rep[1:] if m.group(0)[:1].isupper() else rep, text, flags=re.I)
    return text.replace("opinion opinion", "opinion")


def _plain_plan(plan):
    plan["summary"] = plain(plan.get("summary"))
    plan["recommendations"] = [plain(r) for r in plan.get("recommendations") or []]
    for c in plan.get("charts") or []:
        c["title"], c["insight"] = plain(c.get("title")), plain(c.get("insight"))
    return plan


def plan_and_save(project, run_id):
    pid = str(project["_id"])
    R = mongo.get_results(pid, run_id)
    plan = _plain_plan(make_plan(project, R))
    mongo.save_result(pid, run_id, "chart_plan", [plan])
    return plan
