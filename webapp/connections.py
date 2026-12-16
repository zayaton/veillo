"""Connected accounts: the expert pastes their own social media keys once, every project uses them.

The keys go to storage/credentials.py (encrypted in MongoDB). The page never shows a saved key
again, only its last 4 characters, and each network has a Test button (one real API call)."""
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from pipeline.sources import keys
from storage import credentials, mongo

bp = Blueprint("connections", __name__)


@bp.route("/connections")
@login_required
def page():
    saved = credentials.summary(current_user.id)
    env = {p: bool(keys.from_env(p)) for p in keys.PLATFORMS}
    return render_template("connections.html", platforms=keys.PLATFORMS, saved=saved, env=env,
                           back=_local(request.args.get("back")))


def _local(path):
    """Only a path of this site (no open redirect to another site)."""
    return path if path and path.startswith("/") and not path.startswith("//") else None


@bp.route("/connections/<platform>", methods=["POST"])
@login_required
def save(platform):
    """Saves the fields, then tests them right away so the expert knows at once if they work."""
    spec = keys.PLATFORMS.get(platform)
    if not spec:
        return jsonify({"ok": False, "message": "Unknown network"}), 404
    data = request.get_json(silent=True) or {}
    fields = {f: str(data.get(f) or "").strip() for f, _, _ in spec["fields"]}
    missing = [label for f, label, _ in spec["fields"] if not fields[f]]
    if missing:
        return jsonify({"ok": False, "message": "Fill in: " + ", ".join(missing)})
    ok, msg = keys.test(platform, fields)
    test = {"ok": ok, "message": msg, "at": mongo.now()}
    credentials.save(current_user.id, platform, fields, test)
    return jsonify({"ok": ok, "message": msg, "hint": credentials.summary(current_user.id)[platform]["hint"]})


@bp.route("/connections/<platform>/test", methods=["POST"])
@login_required
def retest(platform):
    k = credentials.get(current_user.id, platform) or keys.from_env(platform)
    if platform not in keys.PLATFORMS or not k:
        return jsonify({"ok": False, "message": "No key saved"})
    ok, msg = keys.test(platform, k)
    credentials.set_test(current_user.id, platform, {"ok": ok, "message": msg, "at": mongo.now()})
    return jsonify({"ok": ok, "message": msg})


@bp.route("/connections/<platform>/delete", methods=["POST"])
@login_required
def remove(platform):
    credentials.delete(current_user.id, platform)
    flash(keys.PLATFORMS.get(platform, {}).get("label", "The network") + " is disconnected: its key was deleted.", "info")
    return redirect(url_for("connections.page"))
