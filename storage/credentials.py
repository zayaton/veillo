"""The expert's own access keys for social media (teacher's request, 2026-12-16).

The expert connects their accounts ONCE (page "Connected accounts"), and every project uses them.
Keys are secrets, so they are never stored in clear text:

    MongoDB collection `credentials`, one document per (user, platform):
        {user_id, platform, secret: <encrypted JSON of the fields>, hint: "••••4f2a",
         saved_at, test: {ok, message, at}}

Encryption: Fernet (AES-128-CBC + HMAC-SHA256, from the `cryptography` package). The key is derived
from the app's SECRET_KEY (in .env, shared by the website and the worker), so a copy of the
database alone reveals nothing. The website never sends a saved key back to the browser.
"""
import base64
import hashlib
import json
import os

from storage import mongo


def _fernet():
    from cryptography.fernet import Fernet
    secret = (os.environ.get("SECRET_KEY") or "dev-only-secret").encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(b"veillo-credentials|" + secret).digest())
    return Fernet(key)


def _hint(fields):
    """Last 4 characters of the longest value: enough to recognise a key, useless to steal it."""
    longest = max((str(v) for v in fields.values() if v), key=len, default="")
    return "••••" + longest[-4:] if len(longest) >= 8 else "••••"


def save(user_id, platform, fields, test=None):
    token = _fernet().encrypt(json.dumps(fields).encode("utf-8")).decode("ascii")
    mongo.db().credentials.update_one(
        {"user_id": str(user_id), "platform": platform},
        {"$set": {"secret": token, "hint": _hint(fields), "saved_at": mongo.now(), "test": test}},
        upsert=True)


def set_test(user_id, platform, test):
    mongo.db().credentials.update_one({"user_id": str(user_id), "platform": platform}, {"$set": {"test": test}})


def delete(user_id, platform):
    mongo.db().credentials.delete_one({"user_id": str(user_id), "platform": platform})


def summary(user_id):
    """{platform: {hint, saved_at, test}}: what the page shows (never the keys themselves)."""
    out = {}
    for d in mongo.db().credentials.find({"user_id": str(user_id)}, {"secret": 0}):
        out[d["platform"]] = {"hint": d.get("hint"), "saved_at": d.get("saved_at"), "test": d.get("test")}
    return out


def load(user_id):
    """{platform: {field: value}} decrypted, for the pipeline. A key that can't be decrypted
    (SECRET_KEY changed) is skipped: the expert sees "not connected" and enters it again."""
    from cryptography.fernet import InvalidToken
    f = _fernet()
    out = {}
    if not user_id:
        return out
    for d in mongo.db().credentials.find({"user_id": str(user_id)}):
        try:
            out[d["platform"]] = json.loads(f.decrypt(d["secret"].encode("ascii")))
        except (InvalidToken, ValueError, KeyError):
            continue
    return out


def get(user_id, platform):
    return load(user_id).get(platform)
