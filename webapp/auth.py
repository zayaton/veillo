"""Sign-up, login, logout.

Passwords are never stored: we store a salted hash (Werkzeug, scrypt). At login we hash the typed
password with the same salt and compare. The logged-in user is remembered in a signed session
cookie (Flask-Login); routes decorated with @login_required refuse anonymous visitors.
"""
import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import UserMixin, current_user, login_required, login_user, logout_user
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

from storage import mongo

bp = Blueprint("auth", __name__)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class User(UserMixin):
    def __init__(self, doc):
        self.id = str(doc["_id"])
        self.email = doc["email"]
        self.name = doc.get("name") or doc["email"].split("@")[0]

    @property
    def initials(self):
        parts = self.name.split()
        return "".join(p[0] for p in parts[:2]).upper() or "?"


def load_user(user_id):
    doc = mongo.get_user(user_id)
    return User(doc) if doc else None


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for("projects.list_projects"))
    form = {"name": "", "email": ""}
    if request.method == "POST":
        form = {"name": request.form.get("name", "").strip(),
                "email": request.form.get("email", "").strip().lower()}
        password = request.form.get("password", "")
        error = None
        if not form["name"]:
            error = "Please enter your name."
        elif not EMAIL_RE.match(form["email"]):
            error = "This email address doesn't look valid."
        elif len(password) < 8:
            error = "Your password needs at least 8 characters."
        if not error:
            try:
                uid = mongo.create_user(form["email"], form["name"], generate_password_hash(password))
                login_user(load_user(uid), remember=True)
                return redirect(url_for("projects.list_projects"))
            except DuplicateKeyError:
                error = "An account already exists with this email."
        flash(error, "error")
    return render_template("auth/signup.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("projects.list_projects"))
    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        doc = mongo.get_user_by_email(email)
        if doc and check_password_hash(doc["password_hash"], request.form.get("password", "")):
            login_user(User(doc), remember=bool(request.form.get("remember")))
            nxt = request.args.get("next")
            return redirect(nxt if nxt and nxt.startswith("/") else url_for("projects.list_projects"))
        flash("Wrong email or password.", "error")
    return render_template("auth/login.html", email=email)


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))
