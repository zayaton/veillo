"""Everything that talks to MongoDB goes through this file (website AND pipeline)."""
import os
import datetime as dt

from bson import ObjectId
from pymongo import MongoClient, ASCENDING, DESCENDING, ReturnDocument, TEXT

_client = None


def now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def db():
    """One MongoClient per process (it is thread-safe and keeps a connection pool)."""
    global _client
    if _client is None:
        _client = MongoClient(os.environ.get("MONGO_URI", "mongodb://localhost:27017/veillo"),
                              serverSelectionTimeoutMS=8000, tz_aware=False)
    return _client.get_default_database()


def oid(value):
    try:
        return ObjectId(str(value))
    except Exception:
        return None


def ensure_indexes():
    d = db()
    d.users.create_index("email", unique=True)
    d.projects.create_index([("owner_id", ASCENDING), ("created_at", DESCENDING)])
    d.jobs.create_index([("status", ASCENDING), ("created_at", ASCENDING)])
    d.results.create_index([("project_id", ASCENDING), ("run_id", ASCENDING), ("table", ASCENDING)])
    # Full-text index: MongoDB stems each document with the analyzer of its own language
    # (field `language` = "english" | "french"), so "prix" also matches "Prix", "price" matches "prices".
    d.documents.create_index([("title", TEXT), ("text", TEXT)], name="fulltext",
                             weights={"title": 3, "text": 1}, default_language="english",
                             language_override="language")
    d.documents.create_index([("project_id", ASCENDING), ("run_id", ASCENDING)])
    d.documents.create_index([("project_id", ASCENDING), ("record_id", ASCENDING)])
    d.reports.create_index([("project_id", ASCENDING), ("frequency", ASCENDING), ("period_start", DESCENDING)],
                           unique=True)
    d.projects.create_index([("monitoring.next_run_at", ASCENDING)])


# ------------------------------------------------------------------ users
def create_user(email, name, password_hash):
    res = db().users.insert_one({"email": email.lower().strip(), "name": name.strip(),
                                 "password_hash": password_hash, "created_at": now()})
    return str(res.inserted_id)


def get_user_by_email(email):
    return db().users.find_one({"email": email.lower().strip()})


def get_user(user_id):
    return db().users.find_one({"_id": oid(user_id)})


# ------------------------------------------------------------------ projects
def create_project(owner_id, data):
    data = dict(data)
    data.update({"owner_id": str(owner_id), "status": "draft", "urls": [], "suggestions": None,
                 "progress": None, "last_run_id": None, "runs": [],
                 "created_at": now(), "updated_at": now()})
    return str(db().projects.insert_one(data).inserted_id)


def get_project(project_id, owner_id=None):
    q = {"_id": oid(project_id)}
    if owner_id is not None:
        q["owner_id"] = str(owner_id)
    return db().projects.find_one(q)


def list_projects(owner_id):
    return list(db().projects.find({"owner_id": str(owner_id)}).sort("created_at", DESCENDING))


def update_project(project_id, fields):
    fields = dict(fields, updated_at=now())
    db().projects.update_one({"_id": oid(project_id)}, {"$set": fields})


def delete_project(project_id, owner_id):
    pid = str(project_id)
    db().projects.delete_one({"_id": oid(pid), "owner_id": str(owner_id)})
    db().results.delete_many({"project_id": pid})
    db().documents.delete_many({"project_id": pid})
    db().jobs.delete_many({"project_id": pid})
    db().reports.delete_many({"project_id": pid})


def set_progress(project_id, pct, stage, message, status=None):
    """Called by the pipeline after each step; the progress page polls it."""
    entry = {"t": now().strftime("%H:%M:%S"), "stage": stage, "msg": message}
    update = {"$set": {"progress.pct": int(pct), "progress.stage": stage,
                       "progress.message": message, "updated_at": now()},
              "$push": {"progress.log": {"$each": [entry], "$slice": -60}}}
    if status:
        update["$set"]["status"] = status
    db().projects.update_one({"_id": oid(project_id)}, update)


# ------------------------------------------------------------------ job queue
def enqueue_job(project_id, run_id, scheduled=False):
    db().jobs.insert_one({"project_id": str(project_id), "run_id": run_id, "status": "queued",
                          "scheduled": scheduled, "created_at": now()})


def claim_next_job():
    """Atomic: find the oldest queued job AND mark it running in one operation,
    so two workers can never take the same job."""
    return db().jobs.find_one_and_update(
        {"status": "queued"},
        {"$set": {"status": "running", "started_at": now()}},
        sort=[("created_at", ASCENDING)], return_document=ReturnDocument.AFTER)


INTERVALS = {"daily": dt.timedelta(days=1), "weekly": dt.timedelta(days=7)}


def next_run_at(monitoring, after=None):
    """When the next automatic collection is due (None = no continuous collection)."""
    m = monitoring or {}
    if m.get("paused") or m.get("collect") not in INTERVALS:
        return None
    return (after or now()) + INTERVALS[m["collect"]]


def enqueue_due_projects(make_run_id):
    """The SCHEDULER (called by the worker every few seconds): every monitored project whose next
    collection is due gets a job. find_one_and_update moves next_run_at forward in the same atomic
    operation, so a project is never queued twice even with several workers."""
    queued = []
    while True:
        p = db().projects.find_one_and_update(
            {"monitoring.next_run_at": {"$lte": now()}, "monitoring.paused": {"$ne": True},
             "monitoring.collect": {"$in": list(INTERVALS)}, "status": {"$nin": ["queued", "running"]}},
            [{"$set": {"monitoring.next_run_at": {"$dateAdd": {
                "startDate": "$$NOW", "unit": "day",
                "amount": {"$cond": [{"$eq": ["$monitoring.collect", "weekly"]}, 7, 1]}}}}}],
            return_document=ReturnDocument.AFTER)
        if not p:
            return queued
        run_id = make_run_id()
        update_project(p["_id"], {"status": "queued", "current_run_id": run_id,
                                  "progress": {"pct": 0, "stage": "queued", "log": [],
                                               "message": "Scheduled collection: waiting for the worker…"}})
        enqueue_job(p["_id"], run_id, scheduled=True)
        queued.append((str(p["_id"]), run_id))


def finish_job(job_id, status, error=None):
    db().jobs.update_one({"_id": job_id}, {"$set": {"status": status, "error": error,
                                                     "finished_at": now()}})


def reset_stale_jobs():
    """If the worker crashed in the middle of a job, put it back in the queue at restart."""
    db().jobs.update_many({"status": "running"}, {"$set": {"status": "queued"}})


# ------------------------------------------------------------------ results
def save_result(project_id, run_id, table, rows):
    db().results.replace_one({"project_id": str(project_id), "run_id": run_id, "table": table},
                             {"project_id": str(project_id), "run_id": run_id, "table": table,
                              "rows": rows, "saved_at": now()}, upsert=True)


def get_results(project_id, run_id):
    """Returns {table_name: rows} for one run."""
    out = {}
    for doc in db().results.find({"project_id": str(project_id), "run_id": run_id}):
        out[doc["table"]] = doc["rows"]
    return out


# ------------------------------------------------------------------ period reports (Spark job 3)
def save_report(report):
    key = {"project_id": report["project_id"], "frequency": report["frequency"],
           "period_start": report["period_start"]}
    db().reports.update_one(key, {"$set": report, "$setOnInsert": {"first_generated_at": now()}}, upsert=True)


def list_reports(project_id, frequency, limit=60):
    return list(db().reports.find({"project_id": str(project_id), "frequency": frequency},
                                  {"headlines": 0, "price_moves": 0, "keywords": 0})
                .sort("period_start", DESCENDING).limit(limit))


def get_report(project_id, frequency, period_start=None):
    q = {"project_id": str(project_id), "frequency": frequency}
    if period_start:
        q["period_start"] = period_start
    return db().reports.find_one(q, sort=[("period_start", DESCENDING)])


# ------------------------------------------------------------------ documents (full-text search)
def replace_documents(project_id, run_id, docs):
    db().documents.delete_many({"project_id": str(project_id)})
    if docs:
        db().documents.insert_many(docs, ordered=False)


def search_documents(project_id, run_id, query, entity=None, source_type=None,
                     sentiment=None, limit=50):
    # the collection is cumulative (every run upserts its new documents), like the HDFS lake
    q = {"project_id": str(project_id)}
    if query:
        q["$text"] = {"$search": query}
    if entity:
        q["mentions"] = entity
    if source_type:
        q["source_type"] = source_type
    if sentiment:
        q["sentiment_label"] = sentiment
    proj = {"text": 0}
    cur = db().documents.find(q, proj)
    if query:
        cur = db().documents.find(q, dict(proj, score={"$meta": "textScore"})) \
            .sort([("score", {"$meta": "textScore"})])
    else:
        cur = cur.sort("published_at", DESCENDING)
    return list(cur.limit(limit))


def get_document(project_id, record_id):
    return db().documents.find_one({"project_id": str(project_id), "record_id": record_id})
