"""The orchestrator ("head chef"). Runs the 6 stages of one project run, in order:

    (1) acquisition   websites (HTML, sitemap.xml) + news (RSS, GDELT) + documents (PDF, uploads)
                      + social media (YouTube, Reddit, Mastodon, Bluesky, Telegram, HN, Lemmy)
                      + open data (Wikipedia pageviews, SEC EDGAR)                 ->  0-45 %
    (2) storage       raw records -> HDFS raw zone (JSON Lines, one file per source) -> 45-50 %
    (3) processing    Spark job 1: cleaning, dedup, NLP, only NEW records -> appended to the lake -> 50-72 %
    (4) analysis      Spark job 2: Spark SQL + SWOT + alerts on the lake -> HDFS + MongoDB -> 72-86 %
    (5) reports       Spark job 3: indicators per day / week vs the previous period      -> 86-95 %
    (6) insights      Groq LLM picks the charts that answer the goal  -> MongoDB  -> 96-100 %

Continuous storage: a monitored project is run again every day or week by the worker's scheduler.
The first run is the BASELINE (it also backfills the past periods from dated news); later runs
only add what is new.

After each step it writes the progress in MongoDB; the progress page of the website polls it.
Manual use:   python -m pipeline.run --project <project_id>
"""
import argparse
import datetime as dt
import hashlib
import os
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

from pipeline import config
from pipeline.acquisition import crawler, news_rss, politeness
from storage import hdfs, mongo
from storage.schemas import METRIC_FIELDS, RAW_FIELDS, TIME_RANGES

FETCH_LABEL = {"impersonate": "protected site: read with Scrapling (Chrome impersonation)",
               "stealth": "protected site: read with Scrapling's stealth browser (Cloudflare check solved)",
               "browser": "protected site: read with our headless browser",
               "spider": "crawled by Scrapling's Spider"}


def new_run_id():
    return dt.datetime.utcnow().strftime("%Y%m%d-%H%M%S")


def spark_session(app_name):
    from pyspark.sql import SparkSession
    master = os.environ.get("SPARK_MASTER", "local[*]")
    b = (SparkSession.builder.appName(app_name).master(master)
         .config("spark.sql.session.timeZone", "UTC")
         .config("spark.sql.shuffle.partitions", "8")
         .config("spark.executor.memory", os.environ.get("SPARK_EXECUTOR_MEMORY", "2g"))
         .config("spark.driver.memory", "2g")
         .config("spark.hadoop.dfs.client.use.datanode.hostname", "true")
         .config("spark.ui.showConsoleProgress", "false"))
    if master.startswith("spark://"):
        b = b.config("spark.driver.host", os.environ.get("SPARK_DRIVER_HOST", "worker")) \
             .config("spark.driver.bindAddress", "0.0.0.0")
    spark = b.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark


def _record(base, project_id, run_id):
    rec = {k: None for k in RAW_FIELDS}
    rec.update({k: v for k, v in base.items() if k in RAW_FIELDS})
    key = "|".join(rec.get(k) or "" for k in ("source_type", "platform", "url", "product_name"))
    rec["record_id"] = hashlib.sha1(key.encode("utf-8")).hexdigest()
    rec["project_id"] = project_id
    rec["run_id"] = run_id
    rec["fetched_at"] = dt.datetime.utcnow().isoformat(timespec="seconds")
    if rec.get("domain") is None and rec.get("url") and rec["url"].startswith("http"):
        rec["domain"] = politeness.domain_of(rec["url"])
    return rec


def _metric(base, project_id, run_id):
    rec = {k: None for k in METRIC_FIELDS}
    rec.update({k: v for k, v in base.items() if k in METRIC_FIELDS})
    key = "|".join(str(rec.get(k) or "") for k in ("source", "entity", "metric", "date"))
    rec.update(record_id=hashlib.sha1(key.encode("utf-8")).hexdigest(), project_id=project_id, run_id=run_id,
               fetched_at=dt.datetime.utcnow().isoformat(timespec="seconds"))
    return rec


def connectors():
    """id -> collect function, in the order they run (the slow, rate-limited ones last)."""
    from pipeline.sources import (bluesky, files, forums, gdelt, linkedin, mastodon, meta, reddit, sec_edgar,
                                  telegram, tiktok, wikipedia_views, x, youtube)
    return {"pdf": files.pdfs, "uploads": files.uploads, "youtube": youtube.collect, "telegram": telegram.collect,
            "mastodon": mastodon.collect, "bluesky": bluesky.collect, "reddit": reddit.collect,
            "x": x.collect, "facebook": meta.facebook, "instagram": meta.instagram, "tiktok": tiktok.collect,
            "linkedin": linkedin.collect,
            "hackernews": forums.hackernews, "lemmy": forums.lemmy, "wikipedia_views": wikipedia_views.collect,
            "sec_edgar": sec_edgar.collect, "gdelt": gdelt.collect}


# ------------------------------------------------------------------------------------------ (1)
def acquire(project, run_id, progress, news_days=None):
    """Runs every source the expert switched on. Returns ({file: [raw texts]}, {file: [raw metrics]})."""
    from pipeline import sources
    pid = str(project["_id"])
    from storage import credentials
    try:   # the expert's own keys for the social networks (decrypted only here, in memory)
        creds = credentials.load(project.get("owner_id"))
    except Exception as e:
        creds = {}
        progress(1, "Your connected accounts could not be read this time", tech=str(e)[:120])
    sel = sources.selection(project, creds)
    seeds = [u for u in project.get("urls", []) if u.get("selected", True)]
    keywords = list(project.get("keywords", []))
    keywords += [project.get("company", {}).get("name", "")]
    keywords += [c["name"] for c in project.get("competitors", [])]
    pages, products, feeds, pdf_links, socials = [], [], [], [], []
    blocked_sites = []
    sitemap_pages = 0

    def job(seed):
        depth = 0 if "wikipedia.org" in seed["url"] else None   # an article: no need to crawl the site
        found = {}
        p, pr = crawler.crawl_site(seed["url"], keywords, owner=seed.get("owner") or None, max_depth=depth,
                                   found=found)
        return seed, p, pr, found

    # ---- websites (HTML + sitemap.xml), always
    crawler_name = "Scrapling Spider" if config.CRAWLER == "scrapling" else "BFS + sitemap.xml"
    progress(3, f"Visiting {len(seeds)} website{'s' if len(seeds) != 1 else ''}",
             tech=f"{crawler_name}, depth ≤ {config.MAX_DEPTH}, ≤ {config.MAX_PAGES_PER_SITE} pages/site, robots.txt respected"
                  + (" · Scrapling stealth mode for protected sites" if config.SCRAPLING_STEALTH else ""))
    done = 0
    with ThreadPoolExecutor(max_workers=config.MAX_SITES_IN_PARALLEL) as ex:
        futures = [ex.submit(job, s) for s in seeds]
        for fut in as_completed(futures):
            done += 1
            try:
                seed, p, pr, found = fut.result()
                pages += p
                products += pr
                feeds += [(f, seed.get("owner")) for f in seed.get("feeds", [])]
                pdf_links += found.get("pdf_links", [])
                socials += found.get("socials", [])
                sm = found.get("sitemap") or {}
                sitemap_pages += sm.get("used", 0)
                msg = (f"{politeness.domain_of(seed['url'])}: {len(p)} page{'s' if len(p) != 1 else ''} read, {len(pr)} product{'s' if len(pr) != 1 else ''}"
                       + (f" · {len(found['pdf_links'])} PDF documents found" if found.get("pdf_links") else ""))
                how = FETCH_LABEL.get(found.get("fetch_mode"))
                tech = ((f"{how} · " if how else "")
                        + (f"sitemap.xml lists {sm['listed']} pages · " if sm.get("listed") else "")
                        + (f"{found['rendered']} pages rendered with Playwright · " if found.get("rendered") else "")
                        + (f"{found['catalogue']} products from /products.json · " if found.get("catalogue") else "")
                        + (f"{found['embedded']} products from embedded JSON" + (" / recorded API answers" if found.get("api") else "") + " · " if found.get("embedded") else "")
                        + (f"{found['cards']} products from repeated cards (find_similar) · " if found.get("cards") else "")
                        + ("site layout remembered from the last update" if found.get("remembered") else "")) or None
                if found.get("blocked"):
                    msg, tech = f"{politeness.domain_of(seed['url'])}: skipped, the site {found['blocked']}", None
                    blocked_sites.append({"url": seed["url"], "reason": found["blocked"]})
            except Exception as e:  # one broken site must not stop the run
                msg, tech = "one website could not be read", str(e)
            progress(3 + int(22 * done / max(1, len(seeds))), msg, tech=tech)
    docs = {"pages": [_record(dict(p, platform="website", format="html"), pid, run_id) for p in pages],
            "products": [_record(dict(p, platform="website", format="html"), pid, run_id) for p in products]}
    metrics = {}
    mongo.update_project(pid, {"blocked_sites": blocked_sites})   # shown on the Sources page
    if socials:
        mongo.update_project(pid, {"discovered_socials": socials})
        project = dict(project, crawl_socials=socials)   # used unless the expert curated the list
        progress(26, "Social media accounts found on the websites: " +
                 ", ".join(sorted({f"{a['platform']} {a['handle']}" for a in socials}))[:300])

    # ---- news feeds (XML)
    days = news_days or TIME_RANGES.get(project.get("time_range", "6m"), 183)
    if sel.get("site_rss") and feeds:
        items = []
        for f, owner in feeds[:10]:
            items += news_rss.site_feeds([f], owner=owner)
        docs["site_rss"] = [_record(n, pid, run_id) for n in items if n.get("url")]
        progress(28, f"Websites' own news: {len(items)} articles", tech="site RSS/Atom feeds")
    if project.get("feeds"):
        items, fstats = news_rss.expert_feeds(project, days)
        docs["expert_rss"] = [_record(n, pid, run_id) for n in items if n.get("url")]
        for name, seen, kept in fstats:
            progress(29, f"{name}: {kept} articles about your market" + (f" (out of {seen})" if seen else " (feed not answering)"),
                     tech="expert's RSS feed, filtered on brand names + keywords")
    if sel.get("google_news"):
        gnews = news_rss.google_news(project, days)
        docs["google_news"] = [_record(n, pid, run_id) for n in gnews if n.get("url")]
        progress(31, f"News: {len(gnews)} articles found about your market", tech="Google News RSS")

    # ---- every other connector: documents, social media, open data
    from pipeline.sources import BY_ID
    todo = [(cid, fn) for cid, fn in connectors().items() if sel.get(cid)]
    for i, (cid, fn) in enumerate(todo):
        pct = 32 + int(12 * i / max(1, len(todo)))
        ctx = {"days": days, "run_id": run_id, "pdf_links": pdf_links, "keys": creds,
               "log": lambda m, pct=pct: progress(pct, m),
               "save_file": lambda name, data: hdfs.save_file(f"{hdfs.raw_dir(pid, run_id)}/files/{name}", data)}
        try:
            out = fn(project, ctx) or {}
        except Exception as e:      # a closed API or a missing key must never stop the run
            progress(pct, f"{BY_ID[cid].label}: not available this time", tech=f"{e.__class__.__name__}: {str(e)[:120]}")
            continue
        if out.get("docs"):
            docs[cid] = [_record(d, pid, run_id) for d in out["docs"] if d.get("url") and d.get("text")]
        if out.get("metrics"):
            metrics[cid] = [_metric(m, pid, run_id) for m in out["metrics"] if m.get("value") is not None]
        progress(pct, f"{BY_ID[cid].label}: {len(docs.get(cid, []))} found"
                      + (f", {len(metrics[cid])} figures" if metrics.get(cid) else ""))
    return docs, metrics


# ------------------------------------------------------------------------------------------ main
def run_project(project_id, run_id=None, spark_only=False):
    """spark_only=True re-runs stages 3-4 on raw data already in HDFS for that run_id."""
    project = mongo.get_project(project_id)
    if not project:
        raise ValueError(f"project {project_id} not found")
    run_id = run_id or new_run_id()
    pid = str(project["_id"])

    def progress(pct, msg, stage=None, tech=None):
        """msg = plain sentence shown to the expert; tech = details kept in the worker log for the demo."""
        st = stage or ("acquisition" if pct < 45 else "storage" if pct < 50 else
                       "processing" if pct < 72 else "analysis" if pct < 86 else
                       "reports" if pct < 96 else "insights" if pct < 100 else "done")
        mongo.set_progress(pid, pct, st, msg)
        print(f"[{pid}] {pct:3d}% {st:<11} {msg}" + (f"  | {tech}" if tech else ""), flush=True)

    mongo.update_project(pid, {"status": "running", "current_run_id": run_id,
                               "progress": {"pct": 0, "stage": "queued", "message": "Starting",
                                            "log": [], "started_at": mongo.now()}})
    stats = {}
    previous = [r for r in project.get("runs", []) if r.get("run_id") != run_id]
    # the first collection of the cumulative lake is the BASELINE (also for projects analysed
    # before the lake existed: their old runs are not in it)
    baseline = not previous or not hdfs.has_parquet(hdfs.lake_dir(pid))
    news_days = None
    if not baseline:   # later collections only need the news published since the last one (+ margin)
        last = max((r["finished_at"] for r in previous if r.get("finished_at")), default=mongo.now())
        news_days = max(3, (mongo.now() - last).days + 2)
    try:
        if spark_only:
            progress(48, "Re-using what was already collected", tech=f"raw zone of run {run_id}")
        else:
            progress(1, "First look at your market: we also go back in time" if baseline else
                     f"Update #{len(previous) + 1}: looking for what is new", tech="baseline + backfill" if baseline else "incremental")
            recs, metrics = acquire(project, run_id, progress, news_days=news_days)
            progress(45, "Saving everything we found", tech="raw zone: one JSON Lines file per source")
            for source, rows in recs.items():
                if rows:
                    path = hdfs.save_raw(pid, run_id, source, rows)
                    progress(46, f"Saved {len(rows)} {source.replace('_', ' ')}", tech=f"HDFS {path}")
            for source, rows in metrics.items():
                if rows:
                    path = hdfs.save_raw_metrics(pid, run_id, source, rows)
                    progress(48, f"Saved {len(rows)} figures ({source.replace('_', ' ')})", tech=f"HDFS {path}")
            stats["collected"] = {k: len(v) for k, v in recs.items()}
            stats["collected_metrics"] = {k: len(v) for k, v in metrics.items()}
            if not any(recs.values()):
                raise RuntimeError("Nothing could be collected: check the URLs (blocked or unreachable sites).")

        spark = spark_session(f"veillo-{pid}-{run_id}")
        try:
            from pipeline.processing import job_processing
            from pipeline.analysis import job_analysis, job_reports
            progress(50, "Reading and cleaning everything", tech=f"Spark job 1 (processing) on {os.environ.get('SPARK_MASTER', 'local[*]')}")
            stats["processing"] = job_processing.run(spark, project, run_id, progress, baseline=baseline)
            if not hdfs.has_parquet(hdfs.lake_dir(pid)):
                raise RuntimeError("No usable text after cleaning (wrong language or empty pages).")
            progress(72, "Comparing you with your competitors", tech="Spark job 2 (Spark SQL on the whole lake)")
            job_analysis.run(spark, project, run_id, stats["processing"], progress)
            progress(86, "Writing your weekly reports", tech="Spark job 3 (period reports)")
            try:
                stats["reports"] = job_reports.run(spark, project, run_id, progress)
            except Exception as e:     # reports must not cost the expert the whole run
                traceback.print_exc()
                progress(95, "Reports could not be written this time", tech=str(e))
        finally:
            spark.stop()

        # (5) the LLM never blocks the run: on any problem the dashboard uses a fixed plan
        progress(96, "Choosing the charts that answer your goal", tech="Groq LLM chart planner")
        try:
            from pipeline.analysis import chart_planner
            plan = chart_planner.plan_and_save(project, run_id)
            progress(99, f"{len(plan['charts'])} charts chosen, summary written",
                         tech=(f"by {plan['model']}" if plan["source"] == "groq" else f"fixed plan: {plan['error']}"))
        except Exception as e:
            progress(99, "The summary could not be written this time", tech=str(e))

        run_info = {"run_id": run_id, "finished_at": mongo.now(), "stats": stats}
        if spark_only:   # keep the crawl stats of the original run, and list the run only once
            old = next((r for r in project.get("runs", []) if r.get("run_id") == run_id), {})
            run_info["stats"] = {**old.get("stats", {}), **stats}
            mongo.db().projects.update_one({"_id": project["_id"]}, {"$pull": {"runs": {"run_id": run_id}}})
        done = {"status": "done", "last_run_id": run_id, "updated_at": mongo.now()}
        nxt = mongo.next_run_at(mongo.get_project(pid).get("monitoring"))
        if nxt:
            done["monitoring.next_run_at"] = nxt
        mongo.db().projects.update_one({"_id": project["_id"]}, {"$set": done, "$push": {"runs": run_info}})
        mongo.set_progress(pid, 100, "done", "Done. Your results are ready.", status="done")
    except Exception as e:
        traceback.print_exc()
        mongo.set_progress(pid, (mongo.get_project(pid).get("progress") or {}).get("pct", 0), "failed",
                           f"Error: {e}", status="failed")
        raise
    return run_id


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Run the Veillo pipeline for one project")
    ap.add_argument("--project", required=True)
    ap.add_argument("--run-id")
    ap.add_argument("--spark-only", action="store_true",
                    help="skip the crawl and re-run the 2 Spark jobs on the raw data of --run-id")
    a = ap.parse_args()
    print("run:", run_project(a.project, a.run_id, spark_only=a.spark_only))
