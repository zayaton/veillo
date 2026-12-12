"""Creates a demo account and a ready-to-launch demo project (running-shoes market, US, English).

    docker compose exec worker python3 scripts/demo_project.py            # create
    docker compose exec worker python3 scripts/demo_project.py --launch   # create and launch the analysis
    docker compose exec worker python3 scripts/demo_project.py --reset --launch   # start again from an empty lake

Login: demo@veillo.app / veillo-demo
"""
import sys

from werkzeug.security import generate_password_hash

sys.path.insert(0, "/app")
from storage import mongo  # noqa: E402

EMAIL, PASSWORD = "demo@veillo.app", "veillo-demo"

PROJECT = {
    "name": "Running shoes · US market",
    "domain": "sporting goods, running shoes",
    "goal": "Compare our running range with the main brands: prices, perception, and what the press talks about.",
    "company": {"name": "Decathlon", "aliases": ["Kiprun", "Kalenji"]},
    "competitors": [
        {"name": "Saucony", "aliases": []},
        {"name": "Allbirds", "aliases": []},
        {"name": "On Running", "aliases": ["On Cloud", "On Holding"]},
    ],
    "keywords": ["running shoes", "trail", "carbon plate", "marathon", "price"],
    "topics": ["pricing", "product", "market", "finance"],
    "region": "usa",
    "languages": ["en"],
    "time_range": "6m",
    "alerts": {"price_gap": 15, "sentiment_drop": 0.2, "mention_spike": True, "rising_keyword": True},
    "objectives": ["reputation", "pricing", "launches"],
    "monitoring": {"collect": "daily", "report": "weekly", "paused": False, "next_run_at": None},
}

URLS = [
    {"url": "https://www.decathlon.com/collections/running-shoes", "owner": "Decathlon"},
    {"url": "https://www.decathlon.com/", "owner": "Decathlon"},
    {"url": "https://www.saucony.com/en/home", "owner": "Saucony"},
    {"url": "https://www.allbirds.com/collections/mens-running-shoes", "owner": "Allbirds"},
    {"url": "https://www.on.com/en-us", "owner": "On Running"},
    {"url": "https://en.wikipedia.org/wiki/Decathlon_Group", "owner": "Decathlon"},
    {"url": "https://en.wikipedia.org/wiki/Saucony", "owner": "Saucony"},
    {"url": "https://en.wikipedia.org/wiki/Allbirds", "owner": "Allbirds"},
    {"url": "https://en.wikipedia.org/wiki/On_(company)", "owner": "On Running"},
]


def main(launch=False, reset=False):
    mongo.ensure_indexes()
    user = mongo.get_user_by_email(EMAIL)
    uid = str(user["_id"]) if user else mongo.create_user(EMAIL, "Demo Expert", generate_password_hash(PASSWORD))
    existing = mongo.db().projects.find_one({"owner_id": uid, "name": PROJECT["name"]})
    if existing and reset:
        from storage import hdfs
        mongo.delete_project(existing["_id"], uid)
        hdfs.delete_project(str(existing["_id"]))
        print("old demo project deleted (MongoDB + HDFS)")
        existing = None
    pid = str(existing["_id"]) if existing else mongo.create_project(uid, PROJECT)
    mongo.update_project(pid, {"urls": [dict(u, selected=True, source="expert", badges=[], feeds=[]) for u in URLS]})
    print(f"demo account: {EMAIL} / {PASSWORD}")
    print(f"demo project: {pid}")
    if launch:
        from pipeline.run import new_run_id
        run_id = new_run_id()
        mongo.update_project(pid, {"status": "queued", "current_run_id": run_id,
                                   "progress": {"pct": 0, "stage": "queued", "message": "Waiting…", "log": []}})
        mongo.enqueue_job(pid, run_id)
        print("analysis queued: follow it on http://localhost:5000/projects/%s/progress" % pid)


if __name__ == "__main__":
    main("--launch" in sys.argv, "--reset" in sys.argv)
