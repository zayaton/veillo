"""Downloads: the PDF report and the data (CSV in a zip, or one Excel workbook).

PDF: report/report.html (HTML + print CSS) is rendered to PDF by WeasyPrint. WeasyPrint does not
run JavaScript, so the charts of the PDF are drawn server-side with matplotlib and embedded as PNG.
"""
import base64
import csv
import datetime as dt
import io
import json
import zipfile

from flask import Blueprint, Response, render_template, send_file
from flask_login import login_required

from webapp.dashboard import load

bp = Blueprint("exports", __name__)

EXPORT_TABLES = ["share_of_voice", "sentiment_timeline", "trends", "rising_keywords",
                 "distinctive_keywords", "aspect_matrix", "topics", "prices", "price_index",
                 "price_matches", "sources", "evidence", "swot", "alerts", "kpis"]


def _flat(v):
    if isinstance(v, (list, dict)):
        if isinstance(v, list) and v and isinstance(v[0], dict) and "url" in v[0]:
            return " | ".join(f"{e.get('title')} <{e.get('url')}>" for e in v)
        return json.dumps(v, ensure_ascii=False)
    return v


def _columns(rows):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    return cols


def _slug(project):
    return "".join(c if c.isalnum() else "-" for c in project["name"].lower()).strip("-")[:40] or "project"


@bp.route("/p/<pid>/export/csv")
@login_required
def export_csv(pid):
    project, run_id, R, ctx = load(pid)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in EXPORT_TABLES:
            rows = R.get(name) or []
            s = io.StringIO()
            cols = _columns(rows)
            w = csv.writer(s)
            w.writerow(cols)
            for r in rows:
                w.writerow([_flat(r.get(c)) for c in cols])
            zf.writestr(f"{name}.csv", "﻿" + s.getvalue())   # BOM: Excel opens UTF-8 correctly
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"veillo-{_slug(project)}-{run_id}-csv.zip")


@bp.route("/p/<pid>/export/xlsx")
@login_required
def export_xlsx(pid):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    project, run_id, R, ctx = load(pid)
    wb = Workbook()
    wb.remove(wb.active)
    for name in EXPORT_TABLES:
        rows = R.get(name) or []
        ws = wb.create_sheet(name[:31])
        cols = _columns(rows)
        ws.append(cols)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1E2230")
        for r in rows:
            ws.append([_flat(r.get(c)) for c in cols])
        for i, col in enumerate(cols, start=1):
            width = max([len(str(col))] + [min(60, len(str(_flat(r.get(col)) or ""))) for r in rows[:200]])
            ws.column_dimensions[ws.cell(1, i).column_letter].width = width + 2
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"veillo-{_slug(project)}-{run_id}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ------------------------------------------------------------------------------- PDF report
def _png(fig):
    import matplotlib.pyplot as plt
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=160, bbox_inches="tight")
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


def _style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.spines["left"].set_color("#C9CBD3")
    ax.spines["bottom"].set_color("#C9CBD3")
    ax.tick_params(colors="#4A4E5A", labelsize=8)
    ax.grid(axis="x", color="#ECEDF1", linewidth=0.8)
    ax.set_axisbelow(True)


def charts(R, ctx):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    colors = ctx["colors"]
    out = {}
    sov = R.get("share_of_voice") or []
    if sov:
        fig, ax = plt.subplots(figsize=(6.2, 0.45 * len(sov) + 0.6))
        rows = sorted(sov, key=lambda r: r["share"])
        ax.barh([r["entity"] for r in rows], [100 * r["share"] for r in rows],
                color=[colors.get(r["entity"], "#8A8FA0") for r in rows], height=0.55)
        for i, r in enumerate(rows):
            ax.text(100 * r["share"] + 0.6, i, f"{100 * r['share']:.0f}%", va="center", fontsize=8,
                    color="#22252E")
        ax.set_xlabel("share of voice (%)", fontsize=8, color="#4A4E5A")
        _style(ax)
        out["sov"] = _png(fig)

        fig, ax = plt.subplots(figsize=(6.2, 0.45 * len(sov) + 0.6))
        left = [0] * len(rows)
        for label, col in (("positive", "#169A7A"), ("neutral", "#B7BAC4"), ("negative", "#D64534")):
            vals = [100 * r[label] / r["mentions"] if r["mentions"] else 0 for r in rows]
            ax.barh([r["entity"] for r in rows], vals, left=left, color=col, height=0.55, label=label)
            left = [a + b for a, b in zip(left, vals)]
        ax.legend(fontsize=7, frameon=False, ncol=3, loc="lower center", bbox_to_anchor=(0.5, 1.0))
        ax.set_xlim(0, 100)
        _style(ax)
        out["sentiment"] = _png(fig)

    tl = R.get("sentiment_timeline") or []
    if tl:
        fig, ax = plt.subplots(figsize=(6.2, 2.4))
        by = {}
        for r in tl:
            by.setdefault(r["entity"], []).append(r)
        for e, rows in by.items():
            rows.sort(key=lambda r: r["week"])
            ax.plot([dt.date.fromisoformat(r["week"][:10]) for r in rows], [r["mentions"] for r in rows],
                    color=colors.get(e, "#8A8FA0"), linewidth=1.6, label=e)
        ax.legend(fontsize=7, frameon=False, ncol=4)
        ax.set_ylabel("mentions / week", fontsize=8, color="#4A4E5A")
        _style(ax)
        ax.grid(axis="y", color="#ECEDF1")
        fig.autofmt_xdate()
        out["timeline"] = _png(fig)

    pi = [r for r in (R.get("price_index") or []) if r.get("index_vs_company") is not None]
    if pi:
        fig, ax = plt.subplots(figsize=(6.2, 0.45 * len(pi) + 0.6))
        ax.barh([r["entity"] for r in pi], [r["index_vs_company"] for r in pi],
                color=[colors.get(r["entity"], "#8A8FA0") for r in pi], height=0.55)
        ax.axvline(100, color="#22252E", linewidth=0.8, linestyle="--")
        ax.set_xlabel("median price index (your company = 100)", fontsize=8, color="#4A4E5A")
        _style(ax)
        out["prices"] = _png(fig)
    return out


@bp.route("/p/<pid>/export/pdf")
@login_required
def export_pdf(pid):
    from weasyprint import HTML
    project, run_id, R, ctx = load(pid)
    html = render_template("report/report.html", p=project, R=R, charts=charts(R, ctx),
                           generated=dt.datetime.utcnow(), **ctx)
    pdf = HTML(string=html).write_pdf()
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="veillo-{_slug(project)}-{run_id}.pdf"'})


# ------------------------------------------------------------------------------- period reports
def _period_report(pid, period):
    from flask import abort
    from webapp.dashboard import report_context
    project, run_id, R, ctx = load(pid)
    rep = report_context(project, ctx, period)
    if not rep.get("report") or rep["report"]["period_start"] != period:
        abort(404)
    return project, ctx, rep


@bp.route("/p/<pid>/reports/<period>/csv")
@login_required
def report_csv(pid, period):
    """One row per (indicator, entity): value, previous value, change. Opens in Excel."""
    from pipeline.analysis import indicators as ind
    project, ctx, rep = _period_report(pid, period)
    r = rep["report"]
    s = io.StringIO()
    w = csv.writer(s)
    w.writerow(["period_start", "period_end", "indicator", "label", "entity", "value", "previous_value",
                "change", "unit", "formula"])
    for row in rep["rows"]:
        i = row["ind"]
        for e in ctx["entities"]:
            c = (r["values"].get(i["id"]) or {}).get(e) or {}
            w.writerow([r["period_start"], r["period_end"], i["id"], i["label"], e,
                        ind.display(i["id"], c.get("v")), ind.display(i["id"], c.get("prev")),
                        ind.delta(i["id"], c.get("v"), c.get("prev"))[0], i["unit"], i["formula"]])
    return Response("\ufeff" + s.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": f'attachment; filename="veillo-{_slug(project)}-{rep["freq"]}-{period}.csv"'})


@bp.route("/p/<pid>/reports/<period>/pdf")
@login_required
def report_pdf(pid, period):
    from weasyprint import HTML
    project, ctx, rep = _period_report(pid, period)
    html = render_template("report/period.html", p=project, rep=rep, r=rep["report"],
                           generated=dt.datetime.utcnow(), **ctx)
    pdf = HTML(string=html).write_pdf()
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="veillo-{_slug(project)}-{rep["freq"]}-{period}.pdf"'})
