"""The indicator catalogue: what the expert can choose to follow, period after period.

An INDICATOR is one number per entity (company or competitor) and per period (a day or a week),
for example "share of voice" or "average price change". Which ones matter depends on the project:
a pricing study does not look at the same numbers as a reputation watch. So:

    1. the catalogue below lists every indicator Veillo can compute (with its formula);
    2. suggest() proposes the ones that fit the project's objectives and context: first rules
       (objective -> indicators), then the Groq LLM, which reads the goal and the context in plain
       words and explains each choice. The LLM only picks ids from the catalogue;
    3. the expert ticks / unticks them and can set an alert threshold on each one;
    4. Spark job 3 (job_reports.py) computes ALL of them for every period (it is cheap), and the
       reports show the chosen ones. Changing the selection later needs no new computation.

This file has no Spark code: the website imports it too.
"""
import json
import re

# unit: how the stored value is shown.  "ratio" is stored 0-1 and shown as a %.
# better: "up" = higher is good for the company, "down" = higher is bad, None = neither.
# alert: default threshold offered on the Indicators page (op, value in DISPLAY units).
CATALOGUE = [
    # ---------------------------------------------------------------- from the texts (Spark SQL on the lake)
    {"id": "mentions", "label": "Times cited", "unit": "count", "better": "up", "source": "text",
     "objectives": ["market", "reputation", "launches"],
     "formula": "new articles and pages that name the brand in the period",
     "alert": None},
    {"id": "share_of_voice", "label": "Share of the conversation", "unit": "ratio", "better": "up", "source": "text",
     "objectives": ["market", "reputation"],
     "formula": "out of everything said about the brands you follow, the part about this brand",
     "alert": ("below", 15)},
    {"id": "net_sentiment", "label": "Opinion balance", "unit": "score", "better": "up", "source": "text",
     "objectives": ["reputation", "risks"],
     "formula": "positive minus negative articles, from -100 (all negative) to +100 (all positive)",
     "alert": ("below", -20)},
    {"id": "negative_share", "label": "Negative press", "unit": "ratio", "better": "down", "source": "text",
     "objectives": ["reputation", "risks"],
     "formula": "% of the articles about the brand that are negative",
     "alert": ("above", 40)},
    {"id": "news_coverage", "label": "Press coverage", "unit": "count", "better": "up", "source": "text",
     "objectives": ["market", "launches", "reputation"],
     "formula": "news articles naming the brand",
     "alert": None},
    {"id": "source_reach", "label": "Number of publishers", "unit": "count", "better": "up", "source": "text",
     "objectives": ["market", "reputation"],
     "formula": "different newspapers and websites naming the brand",
     "alert": None},
    {"id": "launch_buzz", "label": "Product & launch buzz", "unit": "count", "better": "up", "source": "text",
     "objectives": ["launches"],
     "formula": "articles about products, launches and innovation",
     "alert": None},
    {"id": "pricing_talk", "label": "Talk about prices", "unit": "count", "better": None, "source": "text",
     "objectives": ["pricing"],
     "formula": "articles about prices, promotions and offers",
     "alert": None},
    {"id": "legal_risk", "label": "Legal trouble & risks", "unit": "count", "better": "down", "source": "text",
     "objectives": ["risks"],
     "formula": "articles about lawsuits, fines, recalls and strikes",
     "alert": ("above", 3)},
    {"id": "corporate_moves", "label": "Corporate moves", "unit": "count", "better": None, "source": "text",
     "objectives": ["corporate"],
     "formula": "articles about partnerships, acquisitions, hiring and managers",
     "alert": None},
    {"id": "finance_news", "label": "Financial news", "unit": "count", "better": None, "source": "text",
     "objectives": ["corporate", "market"],
     "formula": "articles about results, revenue and funding",
     "alert": None},
    # ---------------------------------------------------------------- from the price history
    {"id": "median_price", "label": "Typical price", "unit": "money", "better": None, "source": "price",
     "objectives": ["pricing"],
     "formula": "the middle price of the brand's products in the period",
     "alert": None},
    {"id": "price_index", "label": "Prices vs yours", "unit": "index", "better": None, "source": "price",
     "objectives": ["pricing"],
     "formula": "the brand's typical price with yours = 100 (120 = 20% more expensive)",
     "alert": ("below", 85)},
    {"id": "price_change", "label": "Price change", "unit": "pct", "better": None, "source": "price",
     "objectives": ["pricing"],
     "formula": "average change of each product's price since the last update",
     "alert": ("below", -5)},
    {"id": "price_cuts", "label": "Price cuts", "unit": "count", "better": None, "source": "price",
     "objectives": ["pricing"],
     "formula": "products whose price went down since the last update",
     "alert": ("above", 3)},
    {"id": "promo_rate", "label": "Products on promotion", "unit": "ratio", "better": None, "source": "price",
     "objectives": ["pricing"],
     "formula": "% of products showing a 'was' price higher than the current price",
     "alert": None},
    {"id": "avg_discount", "label": "Average discount", "unit": "pct", "better": None, "source": "price",
     "objectives": ["pricing"],
     "formula": "average discount (was - now) / was of the products on promotion",
     "alert": ("above", 30)},
    {"id": "new_products", "label": "New products", "unit": "count", "better": None, "source": "price",
     "objectives": ["launches", "pricing"],
     "formula": "products seen for the first time in the period",
     "alert": ("above", 0)},
]
BY_ID = {i["id"]: i for i in CATALOGUE}
CORE = ["mentions", "share_of_voice", "net_sentiment"]     # always suggested: every project needs them
MAX_SUGGESTED = 10

# words in the goal / context that reveal an objective even if the expert did not tick it
HINTS = {
    "pricing": r"pri[xc]|pricing|tarif|promo|discount|remise|soldes?|cheap|cher|offre|offer|co[uû]t",
    "launches": r"launch|lancement|nouveau|new product|innovation|innov|gamme|collection|sortie",
    "reputation": r"r[ée]putation|image|brand|marque|avis|review|sentiment|perception|notori",
    "market": r"market|march[ée]|part de|share|tendance|trend|visibilit|position|concurren",
    "risks": r"risk|risque|crise|crisis|scandal|boycott|legal|proc[eè]s|lawsuit|rappel|recall|gr[eè]ve",
    "corporate": r"partenariat|partnership|acqui|merger|fusion|recrut|hiring|lev[ée]e|funding|invest",
}


def objectives_of(project):
    """Ticked objectives + the ones the goal/context text reveals."""
    out = list(project.get("objectives") or [])
    text = " ".join([project.get("goal") or "", project.get("context") or "", project.get("domain") or ""]).lower()
    for obj, rx in HINTS.items():
        if obj not in out and re.search(rx, text):
            out.append(obj)
    return out


# ============================================================================== suggestions
def suggest_rules(project):
    """Rule-based suggestion: every indicator that serves one of the objectives, core ones first."""
    from storage.schemas import OBJECTIVES
    objs = objectives_of(project)
    scored = []
    for ind in CATALOGUE:
        common = [o for o in ind["objectives"] if o in objs]
        if ind["id"] in CORE:
            scored.append((2, ind, common))
        elif common:
            scored.append((1 + 0.1 * len(common), ind, common))
    scored.sort(key=lambda x: -x[0])
    items = []
    for _, ind, common in scored[:MAX_SUGGESTED]:
        why = ("Matches your objective: " + ", ".join(OBJECTIVES[o] for o in common)) if common \
            else "Basic indicator every competitive watch needs."
        items.append({"id": ind["id"], "why": why})
    return {"source": "rules", "model": None, "items": items, "error": None}


SYSTEM = """You help a competitive-intelligence expert choose which indicators to follow, period after period.
You receive the project (domain, goal, objectives, context, company, competitors) and a CATALOGUE of indicators.
Choose the {n} indicators (or fewer) that best answer THIS goal in THIS context, most important first.
For each one, write "why": one short sentence (max 20 words) linking it to the goal or the context.
Only use ids from the catalogue. Write in {lang}. Answer with JSON only:
{{"indicators": [{{"id": "...", "why": "..."}}]}}"""

SCHEMA = {
    "type": "object",
    "properties": {"indicators": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "why": {"type": "string"}},
        "required": ["id", "why"], "additionalProperties": False}}},
    "required": ["indicators"], "additionalProperties": False,
}


def suggest(project):
    """Groq first (reads the goal and the context), rules as fallback. Never raises."""
    from pipeline.analysis import chart_planner
    from storage.schemas import OBJECTIVES
    info = {"domain": project.get("domain"), "goal": project.get("goal"),
            "objectives": [p["label"] for p in project.get("priorities") or []]
                          or [OBJECTIVES.get(o, o) for o in project.get("objectives") or []],
            "context": project.get("context"), "company": (project.get("company") or {}).get("name"),
            "competitors": [c["name"] for c in project.get("competitors", [])],
            "keywords": project.get("keywords")}
    cat = [{"id": i["id"], "label": i["label"], "formula": i["formula"], "objectives": i["objectives"]}
           for i in CATALOGUE]
    messages = [
        {"role": "system", "content": SYSTEM.format(n=MAX_SUGGESTED, lang=chart_planner._goal_language(project))},
        {"role": "user", "content": "PROJECT\n" + json.dumps(info, ensure_ascii=False)
            + "\n\nCATALOGUE\n" + json.dumps(cat, ensure_ascii=False)},
    ]
    try:
        raw, model = chart_planner.ask_groq(messages, timeout=40, schema=SCHEMA, schema_name="indicators",
                                            required_key="indicators", reasoning="low", max_tokens=2500)
    except chart_planner.PlannerError as e:
        out = suggest_rules(project)
        out["error"] = str(e)[:300]
        return out
    items, seen = [], set()
    for x in raw.get("indicators") or []:
        if isinstance(x, dict) and x.get("id") in BY_ID and x["id"] not in seen:
            seen.add(x["id"])
            items.append({"id": x["id"], "why": str(x.get("why") or "").strip()[:200]})
    if len(items) < 3:          # a thin answer: complete it with the rules
        for it in suggest_rules(project)["items"]:
            if it["id"] not in seen and len(items) < MAX_SUGGESTED:
                seen.add(it["id"])
                items.append(it)
    return {"source": "groq", "model": model, "items": items[:MAX_SUGGESTED], "error": None}


# ============================================================================== selection
def selected(project):
    """The expert's choice: [{id, alert: {op, value} | None}] (defaults to the rule suggestion)."""
    sel = project.get("indicators")
    if not sel:
        sel = [{"id": it["id"], "alert": None} for it in suggest_rules(project)["items"]]
    return [s for s in sel if s.get("id") in BY_ID]


def parse_form(form):
    """Indicators page form -> selection list (keeps the catalogue order)."""
    chosen = set(form.getlist("ind"))
    out = []
    for ind in CATALOGUE:
        if ind["id"] not in chosen:
            continue
        alert = None
        if form.get(f"alert_on_{ind['id']}"):
            try:
                alert = {"op": "below" if form.get(f"alert_op_{ind['id']}") == "below" else "above",
                         "value": float(form.get(f"alert_val_{ind['id']}"))}
            except (TypeError, ValueError):
                alert = None
        out.append({"id": ind["id"], "alert": alert})
    return out


# ============================================================================== display + alerts
def display(ind_id, v):
    """Stored value -> value in display units (ratios become %)."""
    if v is None:
        return None
    # ratios become %, the opinion score (-1..+1) becomes a balance from -100 to +100
    return v * 100 if BY_ID[ind_id]["unit"] in ("ratio", "score") else v


def fmt(ind_id, v, currency=""):
    d = display(ind_id, v)
    if d is None:
        return "–"
    u = BY_ID[ind_id]["unit"]
    if u == "count":
        return f"{d:,.0f}".replace(",", " ")
    if u == "ratio":
        return f"{d:.0f}%"
    if u == "score":
        return f"{d:+.0f}"
    if u == "pct":
        return f"{d:+.1f}%" if ind_id == "price_change" else f"{d:.1f}%"
    if u == "index":
        return f"{d:.0f}"
    if u == "money":
        return f"{d:,.2f}".replace(",", " ") + (f" {currency}" if currency else "")
    return str(d)


def delta(ind_id, v, prev):
    """Change vs the previous period: (text, direction 'good'|'bad'|'flat'|'none')."""
    if v is None or prev is None:
        return "", "none"
    ind = BY_ID[ind_id]
    u = ind["unit"]
    if u == "count":
        diff = v - prev
        text = f"{diff:+.0f}" if diff else "="
    elif u == "ratio":
        diff = 100 * (v - prev)
        text = f"{diff:+.1f} pts" if abs(diff) >= 0.05 else "="
    elif u == "score":
        diff = 100 * (v - prev)
        text = f"{diff:+.0f}" if abs(diff) >= 0.5 else "="
    elif u in ("pct",):
        diff = v - prev
        text = f"{diff:+.1f} pts" if abs(diff) >= 0.05 else "="
    else:   # money, index: relative change
        diff = 0 if not prev else 100 * (v - prev) / prev
        text = f"{diff:+.1f}%" if abs(diff) >= 0.05 else "="
    if text == "=" or not ind["better"]:
        return text, "flat"
    good = (diff > 0) == (ind["better"] == "up")
    return text, "good" if good else "bad"


def check_alerts(report, selection, company):
    """Thresholds chosen by the expert, applied to one report. Evaluated when the report is shown,
    so a threshold changed today also applies to past reports."""
    out = []
    for s in selection:
        a = s.get("alert")
        if not a or a.get("value") is None:
            continue
        ind = BY_ID[s["id"]]
        for ent, cell in (report.get("values", {}).get(s["id"]) or {}).items():
            v = display(s["id"], (cell or {}).get("v"))
            if v is None:
                continue
            limit = a["value"]
            if ind["unit"] == "score" and abs(limit) <= 1:   # thresholds saved on the old -1..+1 scale
                limit = 100 * limit
            hit = v < limit if a["op"] == "below" else v > limit
            if hit:
                out.append({"severity": "warning" if ent == company else "info", "indicator": s["id"],
                            "entity": ent,
                            "message": f"{ind['label']} of {ent} is {fmt(s['id'], cell['v'], report.get('currency') or '')}, "
                                       f"{a['op']} your limit of {limit:g}"
                                       + ("%" if ind["unit"] in ("ratio", "pct") else "") + "."})
    out.sort(key=lambda x: x["severity"] != "warning")
    return out
