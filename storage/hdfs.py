"""The only file that knows where things live in HDFS.

Layout of the data lake (one folder per project). Storage is CONTINUOUS: a monitored project is
collected again every day or every week, and every run only ADDS data, nothing is overwritten.

    /veillo/projects/<pid>/raw/<run_id>/<connector>.jsonl <- raw zone: one folder per run, immutable,
                                                            one JSON Lines file per connector
                                                            (pages, products, google_news, gdelt, pdf,
                                                            youtube, reddit, mastodon, telegram...)
    /veillo/projects/<pid>/raw/<run_id>/metrics/*.jsonl  <- raw numbers (pageviews, revenue...)
    /veillo/projects/<pid>/raw/<run_id>/files/           <- original binary files (PDF) as downloaded
    /veillo/projects/<pid>/uploads/                      <- files uploaded by the expert
    /veillo/projects/<pid>/lake/month=YYYY-MM/           <- clean zone: Parquet, ONE cumulative table,
                                                            Spark job 1 appends only the new records
    /veillo/projects/<pid>/prices/month=YYYY-MM/         <- every price seen by every run (history)
    /veillo/projects/<pid>/metrics/month=YYYY-MM/        <- every number seen by every run (history)
    /veillo/projects/<pid>/results/<run_id>/<table>/     <- Spark job 2 (state of the market at run time)
    /veillo/projects/<pid>/reports/<daily|weekly>/       <- Spark job 3 (indicators per period)

Partitioning by month (Hive style folders "month=2026-12"): a query on one week reads only the
folder(s) of that month (partition pruning) instead of the whole history. Month and not day:
a daily partition would create hundreds of tiny files per run (the small files problem).

Python writes the raw files through WebHDFS (HTTP REST API of the NameNode, port 9870).
Spark reads and writes natively through the HDFS RPC protocol (hdfs://namenode:8020).
"""
import json
import os

from hdfs import InsecureClient

ROOT = "/veillo/projects"
_client = None


def client():
    global _client
    if _client is None:
        _client = InsecureClient(os.environ.get("HDFS_WEB_URL", "http://namenode:9870"),
                                 user=os.environ.get("HDFS_USER", "root"), timeout=60)
    return _client


def hdfs_uri(path):
    """Turns /veillo/... into hdfs://namenode:8020/veillo/... for Spark."""
    return os.environ.get("HDFS_URI", "hdfs://namenode:8020").rstrip("/") + path


def raw_dir(project_id, run_id):
    return f"{ROOT}/{project_id}/raw/{run_id}"


def clean_dir(project_id, run_id):
    return f"{ROOT}/{project_id}/clean/{run_id}"


def result_dir(project_id, run_id, table):
    return f"{ROOT}/{project_id}/results/{run_id}/{table}"


def lake_dir(project_id):
    return f"{ROOT}/{project_id}/lake"


def prices_dir(project_id):
    return f"{ROOT}/{project_id}/prices"


def metrics_dir(project_id):
    return f"{ROOT}/{project_id}/metrics"


def uploads_dir(project_id):
    return f"{ROOT}/{project_id}/uploads"


def reports_dir(project_id, frequency):
    return f"{ROOT}/{project_id}/reports/{frequency}"


def has_parquet(path):
    """True if a Spark Parquet folder exists and was written completely (_SUCCESS is written last)."""
    try:
        return client().status(path + "/_SUCCESS", strict=False) is not None or \
            any(n.startswith("month=") for n in client().list(path))
    except Exception:
        return False


def save_raw(project_id, run_id, source, records):
    """Writes all the records of one source as ONE JSON Lines file.
    One big file instead of thousands of small ones: HDFS keeps every file's metadata in the
    NameNode's memory, so many tiny files are the classic 'small files problem'."""
    path = f"{raw_dir(project_id, run_id)}/{source}.jsonl"
    data = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
    client().makedirs(raw_dir(project_id, run_id))
    client().write(path, data=data.encode("utf-8"), overwrite=True)
    return path


def save_raw_metrics(project_id, run_id, source, rows):
    """Numbers go to their own sub-folder: Spark reads texts (*.jsonl) and metrics separately."""
    path = f"{raw_dir(project_id, run_id)}/metrics/{source}.jsonl"
    data = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    client().makedirs(f"{raw_dir(project_id, run_id)}/metrics")
    client().write(path, data=data.encode("utf-8"), overwrite=True)
    return path


def has_raw_metrics(project_id, run_id):
    try:
        return any(n.endswith(".jsonl") for n in client().list(f"{raw_dir(project_id, run_id)}/metrics"))
    except Exception:
        return False


def save_file(path, data):
    """Stores any binary file (PDF, XLSX...) as it is: HDFS does not care about the format."""
    client().makedirs(path.rsplit("/", 1)[0])
    client().write(path, data=data, overwrite=True)
    return path


def read_file(path):
    with client().read(path) as r:
        return r.read()


def delete_file(path):
    try:
        client().delete(path)
    except Exception:
        pass


def list_raw(project_id, run_id):
    try:
        return client().list(raw_dir(project_id, run_id), status=True)
    except Exception:
        return []


def usage(project_id):
    """Size of a project's data lake, shown on the progress page."""
    try:
        s = client().content(f"{ROOT}/{project_id}")
        return {"bytes": s["length"], "files": s["fileCount"], "dirs": s["directoryCount"]}
    except Exception:
        return None


def delete_project(project_id):
    try:
        client().delete(f"{ROOT}/{project_id}", recursive=True)
    except Exception:
        pass
