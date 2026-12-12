# Architecture

Veillo follows the 6 layers of the project's architecture diagram.

| Layer (diagram) | In Veillo | Main files |
|---|---|---|
| External data sources | Expert's URLs (competitor sites, shops, blogs), Google News RSS, sites' own RSS feeds, Wikipedia/Wikidata APIs | `pipeline/discovery/`, `pipeline/acquisition/news_rss.py` |
| Data acquisition | BFS crawler, BeautifulSoup scraper, schema.org product extraction, RSS | `pipeline/acquisition/` |
| Data storage | HDFS (raw JSON Lines, clean Parquet, results Parquet/JSON) + MongoDB (users, projects, queue, documents with text index, results copy) | `storage/` |
| Data processing | Spark job 1: cleaning, integration (entity matching), dedup (exact + MinHash LSH), NLP enrichment, classification (topics, sentiment) | `pipeline/processing/` |
| Intelligence | Spark job 2 (Spark SQL): market/competitor analysis, trends, price monitoring, SWOT, alerts | `pipeline/analysis/` |
| Insights | Groq LLM (free API) chooses the charts that answer the goal and explains them; numbers come from Spark job 2 | `pipeline/analysis/chart_planner.py` |
| Presentation | Flask dashboard (insights, overview, competitors, trends, prices, SWOT, alerts, documents), PDF / Excel / CSV exports | `webapp/` |

## Containers

| Container | Image | Role |
|---|---|---|
| namenode | apache/hadoop:3.3.6 | HDFS metadata (which file, which blocks, where) |
| datanode | apache/hadoop:3.3.6 | HDFS blocks (replication 1: single node) |
| mongo | mongo:7.0 | Operational database |
| spark-master | veillo-app (Spark 3.5.3) | Cluster manager of the Spark standalone cluster |
| spark-worker | veillo-app | Runs the executors (4 cores, 4 GB) |
| web | veillo-app | Flask website served by gunicorn |
| worker | veillo-app | Consumes the job queue, runs the pipeline, Spark driver |

All our containers use **one image** because PySpark executes our Python functions (NLP) on the Spark worker:
the worker needs the same Python, libraries and spaCy models as the driver.

## Life of one analysis

1. The expert clicks **Launch**: `webapp/projects.py` saves the URLs and inserts `{project_id, run_id, status: queued}` in MongoDB `jobs`.
2. `pipeline/worker.py` claims it atomically (`find_one_and_update`) and calls `pipeline/run.py`.
3. **Acquisition** (0–45 %): sites crawled in parallel (one thread per site, sequential inside a site, sitemap.xml
   read first), news RSS, then one connector per selected source (`pipeline/sources/`): PDFs, uploaded files, YouTube,
   Telegram, Mastodon, Bluesky, Reddit, Hacker News, Lemmy, Wikipedia pageviews, SEC EDGAR, GDELT. A failing connector
   is logged and skipped: it never stops the run.
4. **Storage** (45–50 %): one JSON Lines file per source (+ metrics and original PDFs) written to `/veillo/projects/<pid>/raw/<run_id>/` via WebHDFS.
5. **Processing** (50–75 %): Spark job 1 reads raw data with an explicit schema and writes `/clean/<run_id>/` (Parquet), then copies texts to MongoDB.
6. **Analysis** (75–100 %): Spark job 2 registers SQL views and writes every results table to `/results/<run_id>/` and MongoDB `results`.
7. The progress page polls `/projects/<id>/status` every 2 s; at 100 % the dashboard opens.

## Why these choices

* **HDFS for the data lake**: write once / read many, partitioned by project and run (history kept), read natively by Spark.
* **Parquet for clean data and results**: columnar, compressed, schema included; Spark reads only the needed columns.
* **MongoDB for the application**: small, frequently updated documents (accounts, projects, progress), a text index for keyword search, and a fast copy of the results for the dashboard.
* **A job queue in MongoDB instead of Kafka/Airflow**: one-shot analyses, a single consumer; the producer/consumer pattern is the same, without extra containers.
* **Rules for SWOT and alerts**: reproducible, explainable, every point linked to its evidence.
* **An LLM plans the Insights charts, Spark computes them**: every goal is different, so fixed charts cannot answer
  them all. The LLM (Groq, `openai/gpt-oss-120b`, fallback `qwen/qwen3.8-27b`) receives the goal and a menu of the
  charts our results can feed, and answers in strict JSON. The code then checks the answer (real datasets only, at least
  6 chart types, at most 2 of each) and draws every chart from the results tables, so no number comes from the LLM.
  Without a key or when Groq is unreachable, a fixed set of charts is shown.
* **Scaling**: add DataNodes and Spark workers in `docker-compose.yml`; no code change.
