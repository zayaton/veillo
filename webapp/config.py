"""Reads the settings from the environment (.env, loaded by docker compose)."""
import os


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-secret")
    MONGO_URI = os.environ.get("MONGO_URI", "mongodb://localhost:27017/veillo")
    WTF_CSRF_TIME_LIMIT = None            # CSRF token valid for the whole session
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    MAX_CONTENT_LENGTH = 25_000_000       # uploaded files (PDF, CSV...) up to 25 MB
    REMEMBER_COOKIE_DURATION = 60 * 60 * 24 * 14
    # Links shown on the progress page (the UIs of the big-data components, for the demo)
    SPARK_UI = os.environ.get("SPARK_UI_URL", "http://localhost:8080")
    SPARK_APP_UI = os.environ.get("SPARK_APP_UI_URL", "http://localhost:4040")
    HDFS_UI = os.environ.get("HDFS_UI_URL", "http://localhost:9870")
