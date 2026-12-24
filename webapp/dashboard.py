"""Dashboard routes. Each tab asks MongoDB for the results tables of the selected run and renders them.

The results were computed by Spark job 2 and copied into MongoDB `results` (one document per table),
so a page load is a couple of small MongoDB reads, not a Spark job.
"""
from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from pipeline.analysis import focus
from storage import mongo
from storage.schemas import TOPICS

bp = Blueprint("dashboard", __name__)
TABS = ["insights", "overview", "channels", "competitors", "trends", "prices", "swot", "alerts", "documents"]

# Fixed colour per entity: the company always gets the accent colour, competitors get the next ones.
PALETTE = ["#2347D9", "#12A27E", "#E0912B", "#8A5CD6", "#D9475A", "#5D6B7E", "#2BA9C9", "#B08A2E"]


def load(pid):
    project = mongo.get_project(pid, owner_id=current_user.id)
    if not project:
        abort(404)
    runs = project.get("runs", [])
    run_id = request.args.get("run") or project.get("last_run_id")
    if not run_id:
        return project, None, {}, {}
    R = mongo.get_results(pid, run_id)
    entities = [project["company"]["name"]] + [c["name"] for c in project.get("competitors", [])]
    colors = {e: PALETTE[i % len(PALETTE)] for i, e in enumerate(entities)}
    run = next((r for r in runs if r["run_id"] == run_id), None)
    ctx = {"entities": entities, "colors": colors, "company": project["company"]["name"],
           "run": run, "runs": list(reversed(runs)), "run_id": run_id, "topics_labels": focus.topic_labels(project)}
    return project, run_id, R, ctx


@bp.route("/p/<pid>")
@login_required
def home(pid):
    return redirect(url_for("dashboard.tab", pid=pid, tab="insights"))


@bp.route("/p/<pid>/<tab>")
@login_required
def tab(pid, tab):
    if tab not in TABS:
        abort(404)
    project, run_id, R, ctx = load(pid)
    if not run_id:
        if project.get("status") in ("queued", "running"):
            return redirect(url_for("projects.progress", pid=pid))
        return redirect(url_for("projects.urls", pid=pid))
    extra = {}
    if tab == "documents":
        q = request.args.get("q", "").strip()
        f = {"entity": request.args.get("entity") or None,
             "source_type": request.args.get("source") or None,
             "sentiment": request.args.get("sentiment") or None}
        extra["docs"] = mongo.search_documents(pid, run_id, q, **f, limit=80)
        extra["q"] = q
        extra["filters"] = f
    if tab == "insights":
        extra.update(insights_context(project, R, ctx))
    if tab == "channels":
        extra.update(channels_context(R, ctx))
    if tab == "prices":
        extra.update(value_map_context(R, ctx))
    if tab == "overview":
        sov = R.get("share_of_voice", [])
        extra["company_row"] = next((r for r in sov if r["entity"] == ctx["company"]), None)
        extra["rep"] = report_context(project, ctx, None, light=True)
    return render_template(f"dashboard/{tab}.html", p=project, R=R, tab=tab, **ctx, **extra)


PLATFORM_LABELS = {"website": "Websites", "google_news": "Google News", "site_rss": "Sites' news feeds", "gdelt": "World press",
                   "youtube": "YouTube", "reddit": "Reddit", "mastodon": "Mastodon", "bluesky": "Bluesky",
                   "telegram": "Telegram", "hackernews": "Hacker News", "lemmy": "Lemmy", "sec_edgar": "Official figures",
                   "file": "Your files", "expert_rss": "Your newspapers", "x": "X", "facebook": "Facebook",
                   "instagram": "Instagram", "tiktok": "TikTok", "linkedin": "LinkedIn"}
PLATFORM_COLORS = {"website": "#0D1630", "google_news": "#2347D9", "site_rss": "#7D95EA", "gdelt": "#1F9BB8",
                   "youtube": "#C4302B", "reddit": "#FF4500", "mastodon": "#6364FF", "bluesky": "#1185FE",
                   "telegram": "#2A9FD8", "hackernews": "#E0912B", "lemmy": "#12A27E", "sec_edgar": "#5B6476",
                   "file": "#8E5BD8", "expert_rss": "#0E9F8A", "x": "#0F1419", "facebook": "#1877F2",
                   "instagram": "#D62976", "tiktok": "#25F4EE", "linkedin": "#0A66C2"}
TYPE_LABELS = {"page": "Web pages", "product": "Products", "news": "News", "pdf": "PDF documents", "social": "Social posts",
               "video": "Videos", "filing": "Official filings", "upload": "Your files"}
# GDELT country names -> names of the Natural Earth map (only the ones that differ)
MAP_NAMES = {"United States": "United States of America", "Czech Republic": "Czechia", "Bosnia-Herzegovina": "Bosnia and Herz.",
             "Dominican Republic": "Dominican Rep.", "Ivory Coast": "Côte d'Ivoire", "Democratic Republic of the Congo": "Dem. Rep. Congo",
             "Central African Republic": "Central African Rep.", "South Sudan": "S. Sudan", "Macedonia": "North Macedonia",
             "Republic of the Congo": "Congo", "Swaziland": "eSwatini"}


def channels_context(R, ctx):
    """The Channels tab: the variety of sources, social media, the world map and the open data."""
    mix = R.get("source_mix") or []
    by_type = {}
    for r in mix:
        by_type[r["source_type"]] = by_type.get(r["source_type"], 0) + (r["docs"] or 0)
    social = R.get("social") or []
    plats = sorted({r["platform"] for r in social})
    summary = R.get("metric_summary") or []
    series = R.get("metric_series") or []
    return {"mix": mix, "by_type": by_type, "type_labels": TYPE_LABELS, "plat_labels": PLATFORM_LABELS,
            "plat_colors": PLATFORM_COLORS, "social_platforms": plats, "pageviews": [r for r in summary if r["metric"] == "pageviews"],
            "uploaded": [r for r in summary if r["source"] == "upload"], "financials": R.get("financials") or [],
            "chan_data": {"mix": mix, "social": social, "countries": R.get("countries") or [],
                          "series": [r for r in series if r["source"] != "sec_edgar"],
                          "financials": R.get("financials") or [], "summary": summary,
                          "platLabels": PLATFORM_LABELS, "platColors": PLATFORM_COLORS, "typeLabels": TYPE_LABELS,
                          "mapNames": MAP_NAMES}}


def value_map_context(R, ctx):
    """The value-for-money map of the Prices tab (price index x opinion), with a one-line reading.
    The sentence is written by the code from the numbers, not by the LLM."""
    from pipeline.analysis import chart_planner
    C = {"company": ctx["company"], "entities": ctx["entities"], "colors": ctx["colors"]}
    data = chart_planner.ds_value_map(R, C, "bubble", None)
    if not data:
        return {"value_map": None}
    me = next((p for p in data["points"] if p["label"] == ctx["company"]), None)
    parts = []
    for p in data["points"]:
        if me is None or p is me:
            continue
        price = "more expensive" if p["x"] > 105 else "cheaper" if p["x"] < 95 else "about the same price"
        ratio = f" ({p['x'] / 100:.1f}× your price)" if p["x"] > 105 else ""
        opinion = "better liked" if p["y"] > me["y"] + 5 else "less liked" if p["y"] < me["y"] - 5 else "about as well liked"
        parts.append(f"{p['label']} is {price}{ratio} and {opinion} than you ({p['y']:+.0f} vs {me['y']:+.0f}).")
    few = [p["label"] for p in data["points"] if (p.get("products") or 0) < 10]
    if few:
        parts.append(f"Few products read for {', '.join(few)}: add more of their shop pages for a firmer comparison.")
    return {"value_map": data, "value_map_text": " ".join(parts)}


def insights_context(project, R, ctx):
    """The chart plan of the run (chosen by Groq) + the real numbers of each chart (from Spark)."""
    from pipeline.analysis import chart_planner
    plan = (R.get("chart_plan") or [None])[0]
    if plan:   # older plans were saved before some words joined the plain-language list
        plan = chart_planner._plain_plan(dict(plan))
    C = {"company": ctx["company"], "entities": ctx["entities"], "colors": ctx["colors"]}
    if not plan:   # runs made before this feature: fixed plan until the expert asks Groq
        plan = chart_planner.fallback_plan(R, C, error="not generated yet")
    charts = []
    for c in plan.get("charts", []):
        data = chart_planner.build_chart(R, C, c["dataset"], c["type"], c.get("entity") or None)
        if data:
            charts.append(dict(c, data=data))
    return {"plan": plan, "charts": charts}


@bp.route("/p/<pid>/insights/generate", methods=["POST"])
@login_required
def generate_insights(pid):
    """Asks Groq for a new chart plan for the selected run (about 10-20 seconds)."""
    from pipeline.analysis import chart_planner
    project, run_id, R, ctx = load(pid)
    if not run_id:
        abort(404)
    plan = chart_planner._plain_plan(chart_planner.make_plan(project, R))
    mongo.save_result(str(project["_id"]), run_id, "chart_plan", [plan])
    if plan["source"] != "groq":
        flash("Groq could not be reached, so a fixed set of charts is shown. " + (plan.get("error") or ""), "error")
    return redirect(url_for("dashboard.tab", pid=pid, tab="insights", run=request.args.get("run")))


@bp.route("/p/<pid>/ask", methods=["POST"])
@login_required
def ask(pid):
    """The "Ask Veillo" chat: one question (+ the last messages) -> one answer written by Groq
    from the results tables of the selected run. JSON in, JSON out (called by assistant.js)."""
    from pipeline.analysis import assistant
    project, run_id, R, ctx = load(pid)
    body = request.get_json(silent=True) or {}
    report = None
    try:
        rep = report_context(project, ctx, None, light=True)
        if rep.get("report"):
            report = {"period": rep["report"].get("label"), "highlights": [h["text"] for h in rep.get("highlights") or []]}
    except Exception:          # the weekly report is a bonus: the assistant works without it
        report = None
    out = assistant.answer(project, R if run_id else {}, body.get("question"), body.get("history"), report)
    return jsonify(out), (200 if "answer" in out else 503 if "Groq" in out.get("error", "") else 400)


@bp.route("/p/<pid>/doc/<record_id>")
@login_required
def document(pid, record_id):
    project, run_id, R, ctx = load(pid)
    doc = mongo.get_document(pid, record_id)
    if not doc:
        abort(404)
    return render_template("dashboard/document.html", p=project, d=doc, R=R, tab="documents", **ctx)


# ============================================================================== period reports
def _spark_paths(series, entities, colors, w=132, h=30):
    """Inline SVG sparklines: one polyline per entity, all on the same scale."""
    vals = [v for e in entities for v in series.get(e, []) if v is not None]
    if not vals:
        return []
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    n = max(len(s) for s in series.values())
    out = []
    for e in entities:
        pts = []
        for i, v in enumerate(series.get(e, [])):
            if v is None:
                continue
            x = 2 + (w - 4) * (i / max(1, n - 1))
            y = h - 2 - (h - 4) * ((v - lo) / span)
            pts.append(f"{x:.1f},{y:.1f}")
        if len(pts) >= 2:
            out.append({"entity": e, "color": colors.get(e, "#8A8FA0"), "points": " ".join(pts),
                        "last": pts[-1].split(",")})
    return out


def report_context(project, ctx, period=None, light=False):
    """Everything the Reports tab (and the Overview strip) needs for one period."""
    from pipeline.analysis import indicators as ind
    from storage.schemas import REPORT_FREQUENCIES
    pid = str(project["_id"])
    m = project.get("monitoring") or {}
    freq = m.get("report") or "weekly"
    reports = mongo.list_reports(pid, freq)               # newest first, without the heavy fields
    if not reports:
        other = "daily" if freq == "weekly" else "weekly"
        if mongo.list_reports(pid, other, limit=1):      # reports of the other frequency exist
            freq, reports = other, mongo.list_reports(pid, other)
    if not reports:
        return {"freq": freq, "report": None, "reports": [], "rows": [], "monitoring": m,
                "freq_label": REPORT_FREQUENCIES.get(freq, freq)}
    if light:
        report = reports[0]
    else:
        report = mongo.get_report(pid, freq, period) or mongo.get_report(pid, freq)
    sel = ind.selected(project)
    chron = list(reversed(reports))
    cut = [r for r in chron if r["period_start"] <= report["period_start"]][-12:]
    cur = report.get("currency") or ""
    rows = []
    for s in sel:
        i = ind.BY_ID[s["id"]]
        cells = []
        vals = (report.get("values") or {}).get(s["id"]) or {}
        for e in ctx["entities"]:
            c = vals.get(e) or {}
            text, direction = ind.delta(s["id"], c.get("v"), c.get("prev"))
            cells.append({"entity": e, "v": c.get("v"), "text": ind.fmt(s["id"], c.get("v"), cur),
                          "delta": text, "dir": direction})
        series = {e: [ind.display(s["id"], ((r.get("values") or {}).get(s["id"]) or {}).get(e, {}).get("v"))
                      for r in cut] for e in ctx["entities"]}
        rows.append({"ind": i, "alert": s.get("alert"), "cells": cells,
                     "spark": _spark_paths(series, ctx["entities"], ctx["colors"])})
    alerts = ind.check_alerts(report, sel, ctx["company"])
    # highlights: the company's biggest moves + the competitor that gained most mentions
    hl = []
    for r in rows:
        me = r["cells"][0]
        if me["dir"] in ("good", "bad"):
            hl.append({"dir": me["dir"], "text": f"Your {r['ind']['label'].lower()}: {me['text']} ({me['delta']})"})
    ment = (report.get("values") or {}).get("mentions") or {}
    gains = [(e, (c.get("v") or 0) - (c.get("prev") or 0)) for e, c in ment.items() if e != ctx["company"]]
    if gains:
        e, g = max(gains, key=lambda x: x[1])
        if g > 0:
            hl.append({"dir": "flat", "text": f"{e} gained the most attention: +{g:.0f} mentions vs the previous period"})
    return {"freq": freq, "freq_label": REPORT_FREQUENCIES.get(freq, freq), "report": report,
            "reports": reports, "rows": rows, "alerts": alerts, "highlights": hl[:5], "monitoring": m,
            "periods": len(cut)}


@bp.route("/p/<pid>/reports")
@login_required
def reports(pid):
    project, run_id, R, ctx = load(pid)
    if not run_id:
        if project.get("status") in ("queued", "running"):
            return redirect(url_for("projects.progress", pid=pid))
        return redirect(url_for("projects.urls", pid=pid))
    rep = report_context(project, ctx, request.args.get("period"))
    return render_template("dashboard/reports.html", p=project, R=R, tab="reports", rep=rep, **ctx)
