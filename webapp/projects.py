"""Project routes: list, create/edit, Sources page (websites with suggestions + badges, the other
connectors, social accounts, uploaded files), indicators page
(suggested by rules + Groq, chosen by the expert) with the monitoring settings, launch, progress."""
import json
import re

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required

from storage import hdfs, mongo
from storage.schemas import (COLLECT_FREQUENCIES, OBJECTIVES, REGION_LABELS, REPORT_FREQUENCIES,
                             TIME_RANGES, TOPICS)

bp = Blueprint("projects", __name__)
SPLIT = re.compile(r"[,;\n]+")


def parse_list(value):
    return [v.strip() for v in SPLIT.split(value or "") if v.strip()]


def own_project_or_404(pid):
    p = mongo.get_project(pid, owner_id=current_user.id)
    if not p:
        abort(404)
    return p


def focus_of_form(f):
    """The priorities and topics as the form's script keeps them (hidden field focus_json)."""
    from pipeline.analysis import focus
    try:
        raw = json.loads(f.get("focus_json") or "{}")
    except ValueError:
        raw = {}
    fc = focus.clean(raw)
    fc["source"] = raw.get("source") if raw.get("source") in ("groq", "default", "expert") else "expert"
    chosen_p = [p for p in fc["priorities"] if p["on"]]
    chosen_t = [t for t in fc["topics"] if t["on"]]
    objectives = []
    for p in chosen_p:
        objectives += [b for b in p["base"] if b not in objectives]
    return {"focus": fc, "objectives": objectives,
            "priorities": [{"label": p["label"], "base": p["base"]} for p in chosen_p],
            "topic_defs": [{"label": t["label"], "words": t["words"], "base": t["base"]} for t in chosen_t],
            "topics": [t["label"] for t in chosen_t]}


def focus_for_form(project):
    """What the form shows: the saved suggestions, or (older projects) the fixed lists ticked as before."""
    from pipeline.analysis import focus
    if project.get("focus"):
        return project["focus"]
    if not project.get("_id"):
        return {"priorities": [], "topics": [], "source": None}
    d = focus.defaults()
    objs, tops = set(project.get("objectives") or []), set(project.get("topics") or [])
    for p in d["priorities"]:
        p["on"] = p["base"][0] in objs
    for t in d["topics"]:
        t["on"] = t["base"] in tops
    return d


def form_to_project(f):
    names = f.getlist("comp_name")
    aliases = f.getlist("comp_aliases")
    competitors = []
    for i, n in enumerate(names):
        if n.strip():
            competitors.append({"name": n.strip(), "aliases": parse_list(aliases[i] if i < len(aliases) else "")})
    return {
        "name": f.get("name", "").strip(),
        "domain": f.get("domain", "").strip(),
        "goal": f.get("goal", "").strip(),
        "context": f.get("context", "").strip(),
        "company": {"name": f.get("company_name", "").strip(),
                    "aliases": parse_list(f.get("company_aliases"))},
        "competitors": competitors,
        "keywords": parse_list(f.get("keywords")),
        "region": f.get("region") if f.get("region") in REGION_LABELS else "global",
        "languages": [l for l in f.getlist("languages") if l in ("en", "fr")] or ["en", "fr"],
        "time_range": f.get("time_range") if f.get("time_range") in TIME_RANGES else "6m",
        "alerts": {
            "price_gap": float(f.get("alert_price_gap") or 0) if f.get("alert_price_gap_on") else None,
            "sentiment_drop": float(f.get("alert_sentiment_drop") or 0) if f.get("alert_sentiment_drop_on") else None,
            "mention_spike": bool(f.get("alert_mention_spike")),
            "rising_keyword": bool(f.get("alert_rising_keyword")),
        },
        **focus_of_form(f),
    }


def validate(p):
    if not p["name"]:
        return "Give your project a name."
    if not p["company"]["name"]:
        return "Enter your company's name: everything is compared to it."
    if not p["competitors"]:
        return "Add at least one competitor."
    if not p["keywords"]:
        return "Add at least one keyword."
    return None


DEFAULT_FORM = {"name": "", "domain": "", "goal": "", "objectives": [], "context": "", "company": {"name": "", "aliases": []},
                "competitors": [{"name": "", "aliases": []}, {"name": "", "aliases": []}],
                "keywords": [], "topics": [], "region": "global",
                "languages": ["en", "fr"], "time_range": "6m",
                "alerts": {"price_gap": 15, "sentiment_drop": 0.2, "mention_spike": True,
                           "rising_keyword": True}}


def form_context(project, mode):
    return dict(p=project, mode=mode, regions=REGION_LABELS, focus=focus_for_form(project),
                time_ranges={"1m": "Last month", "3m": "Last 3 months", "6m": "Last 6 months",
                             "12m": "Last 12 months"})


@bp.route("/projects")
@login_required
def list_projects():
    projects = mongo.list_projects(current_user.id)
    summary = {}
    for p in projects:      # 3 numbers per card, read from the last analysis
        if not p.get("last_run_id"):
            continue
        rows = {d["table"]: d["rows"] for d in mongo.db().results.find(
            {"project_id": str(p["_id"]), "run_id": p["last_run_id"],
             "table": {"$in": ["kpis", "share_of_voice", "alerts"]}}, {"table": 1, "rows": 1})}
        sov = next((r for r in rows.get("share_of_voice") or [] if r.get("entity") == p["company"]["name"]), {})
        summary[str(p["_id"])] = {"docs": ((rows.get("kpis") or [{}])[0]).get("documents"),
                                  "share": sov.get("share"), "alerts": len(rows.get("alerts") or [])}
    return render_template("projects/list.html", projects=projects, summary=summary,
                           palette=["#12A27E", "#E0912B", "#8A5CD6", "#D9475A", "#5D6B7E", "#2BA9C9", "#B08A2E"])


@bp.route("/projects/new", methods=["GET", "POST"])
@login_required
def new_project():
    if request.method == "POST":
        p = form_to_project(request.form)
        err = validate(p)
        if not err:
            pid = mongo.create_project(current_user.id, p)
            return redirect(url_for("projects.urls", pid=pid))
        flash(err, "error")
        return render_template("projects/new.html", **form_context(p, "new"))
    return render_template("projects/new.html", **form_context(DEFAULT_FORM, "new"))


@bp.route("/projects/focus/suggest", methods=["POST"])
@login_required
def focus_suggest():
    """The form asks: what should matter for THIS industry and goal? (Groq, fixed lists as fallback)"""
    from pipeline.analysis import focus
    d = request.get_json(silent=True) or {}
    info = {k: str(d.get(k) or "")[:600] for k in ("domain", "goal", "context", "company", "region")}
    info["competitors"] = [str(c)[:60] for c in (d.get("competitors") or [])][:8]
    info["keywords"] = [str(k)[:60] for k in (d.get("keywords") or [])][:12]
    out = focus.suggest(info)
    return jsonify({k: out.get(k) for k in ("source", "priorities", "topics", "error")})


@bp.route("/projects/<pid>/edit", methods=["GET", "POST"])
@login_required
def edit_project(pid):
    project = own_project_or_404(pid)
    if request.method == "POST":
        p = form_to_project(request.form)
        err = validate(p)
        if not err:
            changed_entities = (p["company"] != project.get("company") or
                                p["competitors"] != project.get("competitors"))
            if changed_entities:
                p["suggestions"] = None          # recompute Wikipedia suggestions
            mongo.update_project(pid, p)
            return redirect(url_for("projects.urls", pid=pid))
        flash(err, "error")
        p["_id"] = project["_id"]
        p["runs"] = project.get("runs", [])
        return render_template("projects/new.html", **form_context(p, "edit"))
    return render_template("projects/new.html", **form_context(project, "edit"))


@bp.route("/projects/<pid>/urls")
@login_required
def urls(pid):
    from pipeline import sources
    project = own_project_or_404(pid)
    entities = [project["company"]["name"]] + [c["name"] for c in project.get("competitors", [])]
    from pipeline.acquisition.news_rss import build_queries
    queries = [q for _, q in build_queries(project, TIME_RANGES.get(project.get("time_range"), 183))]
    from storage import credentials
    creds = credentials.load(current_user.id)
    catalogue = [dict(id=s.id, label=s.label, category=s.category, fmt=s.fmt, about=s.about, platform=s.platform,
                      available=s.available(creds), status=sources.status(s, creds)) for s in sources.CATALOGUE]
    return render_template("projects/urls.html", p=project, entities=entities, queries=queries,
                           catalogue=catalogue, categories=sources.CATEGORIES, chosen=sources.selection(project, creds),
                           accounts_labels=accounts_labels(),
                           max_upload_mb=current_app.config["MAX_CONTENT_LENGTH"] // 1_000_000)


def accounts_labels():
    from pipeline.sources.accounts import LABELS, READABLE
    return {"labels": LABELS, "readable": sorted(READABLE)}


# ------------------------------------------------------------------ files uploaded by the expert
@bp.route("/projects/<pid>/upload", methods=["POST"])
@login_required
def upload(pid):
    """The file goes straight to HDFS (uploads/). It is parsed at each collection (sources/files.py)."""
    import datetime as dt
    from werkzeug.utils import secure_filename
    from pipeline.sources import parsers
    project = own_project_or_404(pid)
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"ok": False, "error": "No file"}), 400
    name = secure_filename(f.filename) or "file"
    ext = parsers.ext_of(name)
    if ext not in parsers.SUPPORTED:
        return jsonify({"ok": False, "error": f".{ext or '?'} files are not supported"}), 400
    data = f.read()
    try:   # parse once now: the expert sees at once what Veillo understood in the file
        recs, nums, info = parsers.parse_file(name, data, default_entity=project["company"]["name"])
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not read the file ({e.__class__.__name__})"}), 400
    path = f"{hdfs.uploads_dir(pid)}/{dt.datetime.utcnow():%Y%m%d%H%M%S}-{name}"
    hdfs.save_file(path, data)
    item = {"name": name, "hdfs_path": path, "size": len(data), "format": ext, "summary": info,
            "owner": request.form.get("owner") or None, "uploaded_at": mongo.now()}
    mongo.db().projects.update_one({"_id": project["_id"]}, {"$push": {"uploads": item}})
    return jsonify({"ok": True, "file": {k: v for k, v in item.items() if k != "uploaded_at"}})


@bp.route("/projects/<pid>/upload/delete", methods=["POST"])
@login_required
def upload_delete(pid):
    project = own_project_or_404(pid)
    path = (request.get_json(silent=True) or {}).get("hdfs_path")
    if any(u["hdfs_path"] == path for u in project.get("uploads") or []):
        hdfs.delete_file(path)
        mongo.db().projects.update_one({"_id": project["_id"]}, {"$pull": {"uploads": {"hdfs_path": path}}})
    return jsonify({"ok": True})


@bp.route("/projects/<pid>/suggestions")
@login_required
def suggestions(pid):
    project = own_project_or_404(pid)
    if project.get("suggestions") is None or request.args.get("refresh"):
        from pipeline.discovery import wikipedia
        try:
            sug = wikipedia.suggest(project)
        except Exception as e:
            current_app.logger.warning("wikipedia suggestions failed: %s", e)
            sug = []
        mongo.update_project(pid, {"suggestions": sug})
        project["suggestions"] = sug
    return jsonify({"suggestions": project["suggestions"], "urls": project.get("urls", [])})


@bp.route("/projects/<pid>/check", methods=["POST"])
@login_required
def check(pid):
    own_project_or_404(pid)
    from pipeline.discovery import url_checker
    url = (request.get_json(silent=True) or {}).get("url", "")
    if not url:
        return jsonify({"ok": False, "badges": [{"k": "bad", "label": "Empty URL"}]})
    try:
        return jsonify(url_checker.check(url))
    except Exception as e:
        return jsonify({"url": url, "ok": False, "badges": [{"k": "bad", "label": f"Check failed"}],
                        "error": str(e)})


# ------------------------------------------------------------------ the expert's news feeds (RSS)
@bp.route("/projects/<pid>/feeds/check", methods=["POST"])
@login_required
def feed_check(pid):
    """A feed address or a newspaper's website -> the feed we found, its name and freshness."""
    own_project_or_404(pid)
    from pipeline.acquisition import news_rss
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not url:
        return jsonify({"ok": False, "error": "Paste an address first"})
    try:
        return jsonify(news_rss.discover_feed(url))
    except Exception as e:
        current_app.logger.warning("feed check failed: %s", e)
        return jsonify({"ok": False, "url": url, "error": "We couldn't read this address"})


@bp.route("/projects/<pid>/feeds/suggest")
@login_required
def feed_suggest(pid):
    """Newspapers that write most about the market (cached; ?refresh=1 to search again)."""
    project = own_project_or_404(pid)
    sug = project.get("feed_suggestions")
    if sug is None or request.args.get("refresh"):
        from pipeline.acquisition import news_rss
        try:
            sug = news_rss.suggest_feeds(project)
        except Exception as e:
            current_app.logger.warning("feed suggestions failed: %s", e)
            sug = []
        mongo.update_project(pid, {"feed_suggestions": sug})
    return jsonify({"suggestions": sug, "feeds": project.get("feeds") or []})


@bp.route("/projects/<pid>/launch", methods=["POST"])
@login_required
def launch(pid):
    project = own_project_or_404(pid)
    try:
        url_list = json.loads(request.form.get("urls_json") or "[]")
    except ValueError:
        url_list = []
    clean = []
    seen = set()
    for u in url_list:
        url = (u.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        clean.append({"url": url, "owner": u.get("owner") or None, "selected": bool(u.get("selected", True)),
                      "kind": u.get("kind"), "badges": u.get("badges", []), "feeds": u.get("feeds", []),
                      "socials": [a for a in (u.get("socials") or []) if isinstance(a, dict)][:8],
                      "source": u.get("source", "expert")})
    if not any(u["selected"] for u in clean):
        flash("Select at least one URL to analyse.", "error")
        return redirect(url_for("projects.urls", pid=pid))
    from pipeline import sources
    from pipeline.sources import accounts
    chosen = {k: request.form.get("src_" + k) == "on" for k in sources.BY_ID}
    manual = []
    try:
        typed = json.loads(request.form.get("accounts_json") or "[]")
    except ValueError:
        typed = []
    for a in typed:
        acc = accounts.parse(a.get("url") or "") or (
            {"platform": a.get("platform"), "handle": (a.get("handle") or "").strip().lstrip("/"),
             "url": a.get("url")} if a.get("platform") in accounts.LABELS and a.get("handle") else None)
        if acc:
            acc["owner"] = a.get("owner") or None
            manual.append(acc)
    try:
        typed_feeds = json.loads(request.form.get("feeds_json") or "[]")
    except ValueError:
        typed_feeds = []
    feeds, seen_f = [], set()
    for f in typed_feeds if isinstance(typed_feeds, list) else []:
        u = (f.get("url") or "").strip() if isinstance(f, dict) else ""
        if u.startswith(("http://", "https://")) and u not in seen_f:
            seen_f.add(u)
            feeds.append({"url": u, "title": str(f.get("title") or "")[:80], "site": str(f.get("site") or "")[:80],
                          "selected": bool(f.get("selected", True)), "items": f.get("items"), "latest": f.get("latest")})
    mongo.update_project(pid, {"feeds": feeds[:25]})
    mongo.update_project(pid, {"urls": clean, "sources": chosen, "social_accounts": manual[:30],
                               "accounts_curated": "accounts_json" in request.form})
    return redirect(url_for("projects.indicators_page", pid=pid))


# ------------------------------------------------------------------ step 3: indicators + monitoring
@bp.route("/projects/<pid>/indicators", methods=["GET", "POST"])
@login_required
def indicators_page(pid):
    from pipeline.analysis import indicators as ind
    project = own_project_or_404(pid)
    if request.method == "POST":
        sel = ind.parse_form(request.form)
        if not sel:
            flash("Choose at least one indicator to follow.", "error")
            return redirect(url_for("projects.indicators_page", pid=pid))
        collect = request.form.get("collect") if request.form.get("collect") in COLLECT_FREQUENCIES else "once"
        report = request.form.get("report") if request.form.get("report") in REPORT_FREQUENCIES else "weekly"
        old = project.get("monitoring") or {}
        monitoring = {"collect": collect, "report": report, "paused": False,
                      "next_run_at": old.get("next_run_at") if old.get("collect") == collect else None}
        if collect != "once" and project.get("runs") and not monitoring["next_run_at"]:
            monitoring["next_run_at"] = mongo.next_run_at(monitoring)
        mongo.update_project(pid, {"indicators": sel, "monitoring": monitoring})
        action = request.form.get("action", "save")
        if not project.get("runs") or action == "run":
            if project.get("status") in ("queued", "running"):
                flash("An analysis is already running for this project.", "error")
                return redirect(url_for("projects.progress", pid=pid))
            if not project.get("urls"):
                return redirect(url_for("projects.urls", pid=pid))
            return _enqueue(pid)
        if report != old.get("report"):
            flash("Saved. The " + report + " reports will be built at the next collection "
                  "(use “Collect now” to build them right away).", "info")
        else:
            flash("Indicators saved: the reports now show your new selection.", "info")
        return redirect(url_for("dashboard.reports", pid=pid))
    chosen = {s["id"]: s for s in (project.get("indicators") or [])}
    return render_template("projects/indicators.html", p=project, catalogue=ind.CATALOGUE, chosen=chosen,
                           objectives=OBJECTIVES, active_objectives=ind.objectives_of(project),
                           rules=ind.suggest_rules(project), collect_freqs=COLLECT_FREQUENCIES,
                           report_freqs=REPORT_FREQUENCIES, monitoring=project.get("monitoring") or {})


@bp.route("/projects/<pid>/indicators/suggest")
@login_required
def indicators_suggest(pid):
    """Groq reads the goal + context and picks indicators (cached in the project; ?refresh=1 to redo)."""
    from pipeline.analysis import indicators as ind
    project = own_project_or_404(pid)
    sug = project.get("indicator_suggestions")
    key = [project.get("goal"), project.get("context"), project.get("objectives"), project.get("domain"),
           [p["label"] for p in project.get("priorities") or []]]
    if not sug or sug.get("key") != key or request.args.get("refresh"):
        sug = ind.suggest(project)
        sug["key"] = key
        mongo.update_project(pid, {"indicator_suggestions": sug})
    return jsonify({k: sug.get(k) for k in ("source", "model", "items", "error")})


@bp.route("/projects/<pid>/monitoring", methods=["POST"])
@login_required
def monitoring_toggle(pid):
    """Pause / resume the continuous collection."""
    project = own_project_or_404(pid)
    m = dict(project.get("monitoring") or {})
    m["paused"] = request.form.get("paused") == "1"
    m["next_run_at"] = None if m["paused"] else (m.get("next_run_at") or mongo.next_run_at(m))
    mongo.update_project(pid, {"monitoring": m})
    flash("Monitoring paused." if m["paused"] else "Monitoring resumed.", "info")
    return redirect(request.referrer or url_for("dashboard.reports", pid=pid))


def _enqueue(pid, extra=None):
    from pipeline.run import new_run_id
    run_id = new_run_id()
    fields = dict(extra or {}, status="queued", current_run_id=run_id,
                  progress={"pct": 0, "stage": "queued", "message": "Waiting for the pipeline worker…",
                            "log": []})
    mongo.update_project(pid, fields)
    mongo.enqueue_job(pid, run_id)
    return redirect(url_for("projects.progress", pid=pid))


@bp.route("/projects/<pid>/rerun", methods=["POST"])
@login_required
def rerun(pid):
    project = own_project_or_404(pid)
    if project.get("status") in ("queued", "running"):
        return redirect(url_for("projects.progress", pid=pid))
    if not project.get("urls"):
        return redirect(url_for("projects.urls", pid=pid))
    return _enqueue(pid)


@bp.route("/projects/<pid>/progress")
@login_required
def progress(pid):
    project = own_project_or_404(pid)
    cfg = current_app.config
    return render_template("projects/progress.html", p=project,
                           links={"spark": cfg["SPARK_UI"], "spark_app": cfg["SPARK_APP_UI"],
                                  "hdfs": cfg["HDFS_UI"]})


@bp.route("/projects/<pid>/status")
@login_required
def status(pid):
    project = own_project_or_404(pid)
    prog = project.get("progress") or {}
    out = {"status": project.get("status"), "pct": prog.get("pct", 0), "stage": prog.get("stage"),
           "message": prog.get("message"), "log": prog.get("log", [])[-40:]}
    if prog.get("started_at"):   # the loading page shows the real elapsed time, even after a reload
        out["elapsed"] = max(0, int((mongo.now() - prog["started_at"]).total_seconds()))
    if request.args.get("hdfs"):
        out["hdfs"] = hdfs.usage(pid)
    return jsonify(out)


@bp.route("/projects/<pid>/delete", methods=["POST"])
@login_required
def delete(pid):
    own_project_or_404(pid)
    mongo.delete_project(pid, current_user.id)
    hdfs.delete_project(pid)
    flash("Project deleted.", "info")
    return redirect(url_for("projects.list_projects"))
