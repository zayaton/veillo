"""Starts the website: the Flask application factory.

create_app() builds the app, plugs in the four blueprints (sections of the site) and the login
manager. Gunicorn calls it:  gunicorn "webapp:create_app()"
"""
import datetime as dt
import json

from flask import Flask, redirect, render_template, request, url_for
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect

from storage import mongo
from webapp.config import Config

login_manager = LoginManager()
csrf = CSRFProtect()


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access your projects."

    from webapp.auth import bp as auth_bp, load_user
    from webapp.projects import bp as projects_bp
    from webapp.dashboard import bp as dashboard_bp
    from webapp.exports import bp as exports_bp
    from webapp.connections import bp as connections_bp
    login_manager.user_loader(load_user)
    app.register_blueprint(auth_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(exports_bp)
    app.register_blueprint(connections_bp)

    @app.url_defaults
    def static_version(endpoint, values):
        """/static/css/main.css?v=<last change>: a browser never keeps an old copy after an edit."""
        if endpoint == "static" and "filename" in values:
            import os
            try:
                values["v"] = int(os.stat(os.path.join(app.static_folder, values["filename"])).st_mtime)
            except OSError:
                pass

    try:
        mongo.ensure_indexes()
    except Exception as e:  # MongoDB still starting: indexes will be created by the worker
        app.logger.warning("MongoDB not reachable at startup: %s", e)

    @app.route("/")
    def landing():
        """The public landing page (signed-in experts go straight to their projects)."""
        if current_user.is_authenticated and not request.args.get("site"):
            return redirect(url_for("projects.list_projects"))
        from pipeline import sources
        from pipeline.analysis import chart_planner, indicators
        stats = {"sources": len(sources.CATALOGUE) + 1, "charts": len(chart_planner.CHART_TYPES),
                 "indicators": len(indicators.CATALOGUE), "spark_jobs": 3}
        return render_template("landing.html", catalogue=sources.CATALOGUE, categories=sources.CATEGORIES,
                               stats=stats)

    # ---------------- template helpers
    from storage.schemas import REGION_LABELS
    def plain_query(q):
        """A Google News query for people: ("A" OR "B") ("x" OR y) when:183d  ->  A, B · x, y"""
        import re as _re
        groups = _re.findall(r"\(([^)]*)\)", q or "")
        parts = [", ".join(w.strip().strip('"') for w in g.split(" OR ") if w.strip()) for g in groups]
        return " + ".join(p for p in parts if p) or _re.sub(r"\s*when:\S+", "", q or "")
    app.jinja_env.filters["plain_query"] = plain_query
    app.jinja_env.globals["type_names"] = {"page": "Web page", "product": "Product", "news": "News", "pdf": "PDF document",
                                           "social": "Social media", "video": "Video", "filing": "Official filing",
                                           "upload": "Your file"}
    app.jinja_env.globals["region_label"] = lambda r: REGION_LABELS.get(r, (r or "").upper())

    @app.template_filter("num")
    def num(v, digits=0):
        if v is None:
            return "–"
        try:
            v = float(v)
        except (TypeError, ValueError):
            return v
        if abs(v) >= 1_000_000:
            return f"{v / 1_000_000:.1f}M"
        if abs(v) >= 10_000:
            return f"{v / 1000:.1f}K"
        return f"{v:,.{digits}f}".replace(",", " ")

    @app.template_filter("pct")
    def pct(v, digits=0):
        return "–" if v is None else f"{100 * float(v):.{digits}f}%"

    @app.template_filter("signed")
    def signed(v, digits=2):
        return "–" if v is None else f"{float(v):+.{digits}f}"

    @app.template_filter("date")
    def date(v, fmt="%d %b %Y"):
        if not v:
            return "–"
        if isinstance(v, str):
            try:
                v = dt.datetime.fromisoformat(v.replace("Z", ""))
            except ValueError:
                return v[:10]
        return v.strftime(fmt)

    @app.template_filter("ago")
    def ago(v):
        if not v:
            return "never"
        delta = dt.datetime.utcnow() - v
        s = int(delta.total_seconds())
        if s < 60:
            return "just now"
        if s < 3600:
            return f"{s // 60} min ago"
        if s < 86400:
            return f"{s // 3600} h ago"
        return f"{s // 86400} d ago"

    @app.template_filter("tojson_safe")
    def tojson_safe(v):
        return json.dumps(v, default=str)

    return app
