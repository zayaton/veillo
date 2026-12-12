"""SPARK JOB 3: the period reports (daily or weekly), computed on the cumulative lake.

Job 2 answers "what does the market look like today?". This job answers "what CHANGED this
week (or today) compared with last week (or yesterday)?", for every indicator of the catalogue
(indicators.py), for every entity:

    1. read only the months that matter: the filter on the partition column `month` lets Spark
       skip all the other folders of the lake (partition pruning: see PartitionFilters in explain())
    2. assign each document / price to a period: date_trunc('week', ...) or to_date(...)
    3. one GROUP BY (period, entity) computes all the text indicators at once,
       one more computes the price indicators from the price history (LAG = previous observation)
    4. LAG() over the periods gives each value of the previous period, for the deltas
    5. one report document per period -> MongoDB `reports` (+ the series as Parquet in HDFS)

Backfill: news articles have publication dates going back months, so the very first run already
fills the past periods: a new project immediately shows its last 12 weeks (or 14 days).
The first collection is the BASELINE: undated web pages found on day 1 are the starting point,
not events, so they do not count in the period indicators. After that, a new or changed page
counts in the period where Veillo saw it.
"""
import datetime as dt
import json

from pyspark.sql import functions as F

from storage import hdfs, mongo
from pipeline.analysis.job_analysis import rows_of
from pipeline.analysis.indicators import CATALOGUE
from pipeline.processing.nlp.preprocess import fold

PERIODS = {"daily": 14, "weekly": 12}       # how many periods are (re)computed at each run
STEP = {"daily": 1, "weekly": 7}


def period_bounds(freq, today=None):
    today = today or dt.datetime.utcnow().date()
    cur = today if freq == "daily" else today - dt.timedelta(days=today.weekday())   # weeks start on Monday
    step = dt.timedelta(days=STEP[freq])
    first = cur - step * (PERIODS[freq] - 1)
    return first, cur, step


def label(freq, start):
    if freq == "daily":
        return start.strftime("%a %d %b %Y")
    end = start + dt.timedelta(days=6)
    if start.month == end.month:
        return f"Week of {start.day}–{end.day} {end.strftime('%b %Y')}"
    return f"Week of {start.strftime('%d %b')} – {end.strftime('%d %b %Y')}"


def _period_sql(freq, col):
    return f"to_date({col})" if freq == "daily" else f"CAST(date_trunc('week', {col}) AS DATE)"


TEXT_SQL = """
    WITH m AS (
        SELECT {period} AS period, entity, sentiment_label, source_type, topics,
               COALESCE(news_source, domain) AS src
        FROM rdocs LATERAL VIEW explode(mentions) x AS entity
        WHERE source_type <> 'product' AND (dated OR NOT baseline))
    SELECT period, entity,
           COUNT(*)                                                            AS mentions,
           COUNT(*) / SUM(COUNT(*)) OVER (PARTITION BY period)                 AS share_of_voice,
           (SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END)
            - SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END)) / COUNT(*) AS net_sentiment,
           SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END) / COUNT(*)      AS negative_share,
           SUM(CASE WHEN source_type = 'news' THEN 1 ELSE 0 END)               AS news_coverage,
           COUNT(DISTINCT src)                                                 AS source_reach,
           SUM(CASE WHEN array_contains(topics, 'product') THEN 1 ELSE 0 END)  AS launch_buzz,
           SUM(CASE WHEN array_contains(topics, 'pricing') THEN 1 ELSE 0 END)  AS pricing_talk,
           SUM(CASE WHEN array_contains(topics, 'legal') THEN 1 ELSE 0 END)    AS legal_risk,
           SUM(CASE WHEN arrays_overlap(topics, array('partnership', 'people')) THEN 1 ELSE 0 END) AS corporate_moves,
           SUM(CASE WHEN array_contains(topics, 'finance') THEN 1 ELSE 0 END)  AS finance_news
    FROM m GROUP BY period, entity"""

TOTALS_SQL = """
    SELECT {period} AS period, COUNT(*) AS documents,
           SUM(CASE WHEN source_type = 'news' THEN 1 ELSE 0 END) AS news,
           SUM(CASE WHEN source_type = 'page' THEN 1 ELSE 0 END) AS pages,
           AVG(sentiment_score) AS avg_sentiment
    FROM rdocs WHERE source_type <> 'product' AND (dated OR NOT baseline) GROUP BY {period}"""

PRICE_SQL = """
    WITH o AS (SELECT *, {period} AS period FROM rprices),
    last AS (SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY period, record_id
                                                         ORDER BY observed_at DESC) AS rn FROM o)
             WHERE rn = 1),
    chg AS (SELECT *, LAG(price) OVER (PARTITION BY record_id ORDER BY period) AS prev_price FROM last),
    firsts AS (SELECT record_id, MIN({period_all}) AS first_period FROM allprices GROUP BY record_id),
    p0 AS (SELECT MIN({period_all}) AS p0 FROM allprices)
    SELECT c.period, c.entity, COUNT(*) AS products,
           percentile_approx(c.price, 0.5)                                         AS median_price,
           AVG(CASE WHEN c.old_price > c.price THEN 1.0 ELSE 0.0 END)              AS promo_rate,
           AVG(CASE WHEN c.old_price > c.price THEN 100 * (c.old_price - c.price) / c.old_price END) AS avg_discount,
           AVG(CASE WHEN c.prev_price IS NOT NULL THEN 100 * (c.price - c.prev_price) / c.prev_price END) AS price_change,
           SUM(CASE WHEN c.prev_price IS NOT NULL AND c.price < c.prev_price THEN 1 ELSE 0 END) AS price_cuts,
           SUM(CASE WHEN f.first_period = c.period AND c.period > p0.p0 THEN 1 ELSE 0 END)   AS new_products
    FROM chg c JOIN firsts f ON c.record_id = f.record_id CROSS JOIN p0
    GROUP BY c.period, c.entity"""

PRICE_MOVES_SQL = """
    WITH o AS (SELECT *, {period} AS period FROM rprices),
    last AS (SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY period, record_id
                                                         ORDER BY observed_at DESC) AS rn FROM o) WHERE rn = 1),
    chg AS (SELECT *, LAG(price) OVER (PARTITION BY record_id ORDER BY period) AS prev_price FROM last)
    SELECT * FROM (
        SELECT period, entity, product_name, url, prev_price, price, currency,
               ROUND(100 * (price - prev_price) / prev_price, 1) AS change_pct,
               ROW_NUMBER() OVER (PARTITION BY period ORDER BY ABS(price - prev_price) / prev_price DESC) AS rk
        FROM chg WHERE prev_price IS NOT NULL AND price <> prev_price)
    WHERE rk <= 10"""

KEYWORDS_SQL = """
    WITH k AS (SELECT {period} AS period, kw
               FROM rdocs LATERAL VIEW explode(array_distinct(keywords)) x AS kw
               WHERE dated AND source_type <> 'product'),
    c AS (SELECT period, kw AS keyword, COUNT(*) AS n FROM k GROUP BY period, kw),
    l AS (SELECT *, CASE WHEN LAG(period) OVER (PARTITION BY keyword ORDER BY period) = date_sub(period, {step})
                         THEN LAG(n) OVER (PARTITION BY keyword ORDER BY period) ELSE 0 END AS prev
          FROM c)
    SELECT * FROM (
        SELECT period, keyword, n, prev, (n - prev) / (prev + 1.0) AS growth,
               ROW_NUMBER() OVER (PARTITION BY period ORDER BY (n - prev) / (prev + 1.0) DESC, n DESC) AS rk
        FROM l WHERE n >= 2 AND NOT keyword IN ({names}))
    WHERE rk <= 10"""

HEADLINES_SQL = """
    SELECT * FROM (
        SELECT {period} AS period, record_id, title, url, source_type, news_source, published_at,
               sentiment_label, sentiment_score, mentions,
               ROW_NUMBER() OVER (PARTITION BY {period} ORDER BY ABS(sentiment_score) DESC, published_at DESC) AS rk
        FROM rdocs WHERE source_type <> 'product' AND (dated OR NOT baseline) AND size(mentions) > 0
              AND title IS NOT NULL)
    WHERE rk <= 6"""


def _iso(v):
    return v.isoformat()[:10] if isinstance(v, (dt.date, dt.datetime)) else str(v)[:10]


def run(spark, project, run_id, progress=lambda pct, msg, **kw: None):
    pid = str(project["_id"])
    freq = (project.get("monitoring") or {}).get("report") or "weekly"
    if freq not in PERIODS:
        freq = "weekly"
    first, cur, step = period_bounds(freq)
    horizon = first - step                       # one extra period before, for the first deltas
    month_from = horizon.strftime("%Y-%m")
    company = (project.get("company") or {}).get("name") or ""
    entities = [company] + [c["name"] for c in project.get("competitors", [])]

    # ---- 1. read only the needed months (partition pruning), then the exact dates
    from pipeline.analysis.job_analysis import read_lake
    lake = read_lake(spark, pid)
    rdocs = lake.filter((F.col("month") >= month_from) & (F.col("published_at") >= F.lit(horizon)))
    rdocs.createOrReplaceTempView("rdocs")
    spark.catalog.cacheTable("rdocs")
    has_prices = hdfs.has_parquet(hdfs.prices_dir(pid))
    if has_prices:
        allp = spark.read.parquet(hdfs.hdfs_uri(hdfs.prices_dir(pid)))
        top = allp.groupBy("currency").count().orderBy(F.desc("count")).first()
        currency = (top["currency"] or "") if top else ""
        allp = allp.filter(F.col("currency") == currency) if currency else allp
        allp.createOrReplaceTempView("allprices")
        allp.filter((F.col("month") >= month_from) & (F.col("observed_at") >= F.lit(horizon))) \
            .createOrReplaceTempView("rprices")
    else:
        currency = ""
    progress(87, f"{'Daily' if freq == 'daily' else 'Weekly'} reports from {first} to {cur}",
             tech=f"Spark job 3, partition pruning month >= {month_from}")

    names = set()
    for c in [project.get("company") or {}] + project.get("competitors", []):
        for n in [c.get("name") or ""] + (c.get("aliases") or []):
            names |= set(fold(n).split())
    names_sql = ", ".join("'" + n.replace("'", "") + "'" for n in names if n) or "''"

    per = _period_sql(freq, "published_at")
    text = rows_of(spark.sql(TEXT_SQL.format(period=per)))
    totals = rows_of(spark.sql(TOTALS_SQL.format(period=per)))
    keywords = rows_of(spark.sql(KEYWORDS_SQL.format(period=per, step=STEP[freq], names=names_sql)))
    headlines = rows_of(spark.sql(HEADLINES_SQL.format(period=per)))
    progress(90, "What is said, period by period: done", tech=f"{len(text)} (period, entity) rows, Spark SQL")
    prices, moves = [], []
    if has_prices:
        pp = _period_sql(freq, "observed_at")
        prices = rows_of(spark.sql(PRICE_SQL.format(period=pp, period_all=pp)))
        moves = rows_of(spark.sql(PRICE_MOVES_SQL.format(period=pp)))
        progress(92, "Prices, period by period: done", tech=f"{len(prices)} (period, entity) rows from the price history")
    spark.catalog.uncacheTable("rdocs")

    # ---- 2. index everything by (period, entity)
    cell = {}
    for r in text + prices:
        cell.setdefault((_iso(r["period"]), r["entity"]), {}).update(r)
    for (p, e), r in list(cell.items()):        # price index vs the company, same period
        mine = cell.get((p, company), {}).get("median_price")
        if r.get("median_price") is not None and mine:
            r["price_index"] = 100 * r["median_price"] / mine

    # ---- 3. one report per period, with the previous period's value next to each value
    periods = [first + step * i for i in range(PERIODS[freq])]
    today = dt.datetime.utcnow().date()
    series = []
    reports = []
    for p in periods:
        ps, prev = p.isoformat(), (p - step).isoformat()
        tot = next((t for t in totals if _iso(t["period"]) == ps), {})
        values = {}
        for ind in CATALOGUE:
            vals = {}
            for e in entities:
                c, b = cell.get((ps, e), {}), cell.get((prev, e), {})
                v, pv = c.get(ind["id"]), b.get(ind["id"])
                if ind["unit"] == "count" and ind["source"] == "text":
                    v, pv = v or 0, pv or 0       # no mention = a real zero
                vals[e] = {"v": v, "prev": pv}
                series.append({"period": ps, "entity": e, "indicator": ind["id"],
                               "value": None if v is None else float(v)})
            values[ind["id"]] = vals
        end = p + step
        reports.append({
            "project_id": pid, "frequency": freq, "period_start": ps,
            "period_end": (end - dt.timedelta(days=1)).isoformat(), "label": label(freq, p),
            "complete": end <= today, "run_id": run_id, "generated_at": mongo.now(),
            "currency": currency, "entities": entities,
            "totals": {k: tot.get(k) for k in ("documents", "news", "pages", "avg_sentiment")},
            "values": values,
            "keywords": [{"keyword": k["keyword"], "n": k["n"], "prev": k["prev"], "growth": k["growth"]}
                         for k in keywords if _iso(k["period"]) == ps],
            "headlines": [{k: h.get(k) for k in ("record_id", "title", "url", "source_type", "news_source",
                                                 "published_at", "sentiment_label", "sentiment_score", "mentions")}
                          for h in headlines if _iso(h["period"]) == ps],
            "price_moves": [{k: m.get(k) for k in ("entity", "product_name", "url", "prev_price", "price",
                                                   "change_pct", "currency")}
                            for m in moves if _iso(m["period"]) == ps],
        })

    # ---- 4. save: MongoDB for the website, HDFS for the data lake
    for r in reports:
        mongo.save_report(r)
    if series:
        spark.createDataFrame(series, "period string, entity string, indicator string, value double") \
             .coalesce(1).write.mode("overwrite").parquet(hdfs.hdfs_uri(hdfs.reports_dir(pid, freq) + "/series"))
    latest = reports[-1]
    hdfs.client().write(hdfs.reports_dir(pid, freq) + f"/{latest['period_start']}.json",
                        data=json.dumps(latest, ensure_ascii=False, default=str).encode("utf-8"), overwrite=True)
    progress(95, f"{len(reports)} reports ready", tech=f"MongoDB + HDFS {hdfs.reports_dir(pid, freq)}")
    return {"frequency": freq, "reports": len(reports), "latest": latest["period_start"]}
