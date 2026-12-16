"""SPARK JOB 2: intelligence, written in Spark SQL.

Reads the cumulative lake (all runs so far, inside the project's time range), registers SQL views
and computes every results table = the state of the market at the time of this run:

    docs      : one row per clean record (latest version of each record), every source together
    mentions  : one row per (record, entity mentioned)   <- LATERAL VIEW explode(mentions)
    prices_h  : the price history (every price seen by every run)
    metrics_l : the numbers (Wikipedia pageviews, SEC revenue, uploaded figures), latest value per point

Techniques used (all standard SQL, executed in parallel by Spark):
    GROUP BY aggregations, window functions (SUM() OVER (), AVG() OVER (ROWS 3 PRECEDING),
    LAG(), ROW_NUMBER()), least-squares slope with covar_samp/var_samp, z-scores, percentiles,
    TF-IDF computed in SQL, and a linear FORECAST with regr_slope / regr_intercept (metric_summary).
The SWOT and the alerts (rules) are then derived from these tables in Python (swot.py, alerts.py).
"""
import datetime as dt
import decimal
import json
import math

from pyspark.sql import functions as F

from storage import hdfs, mongo
from pipeline.analysis import swot as swot_rules, alerts as alert_rules
from pipeline.processing.nlp.preprocess import fold


def _jsonable(v):
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):        # Spark SQL decimal arithmetic -> plain float for MongoDB
        v = float(v)
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else round(v, 4)
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def rows_of(df):
    return [_jsonable(r.asDict(recursive=True)) for r in df.collect()]


SQL = {
    "kpis": """
        SELECT COUNT(*)                                              AS documents,
               COUNT(DISTINCT COALESCE(news_source, domain))        AS sources,
               SUM(CASE WHEN source_type = 'news' THEN 1 ELSE 0 END)    AS news,
               SUM(CASE WHEN source_type = 'page' THEN 1 ELSE 0 END)    AS pages,
               SUM(CASE WHEN source_type = 'product' THEN 1 ELSE 0 END) AS products,
               SUM(CASE WHEN source_type IN ('social', 'video') THEN 1 ELSE 0 END) AS social,
               SUM(CASE WHEN source_type IN ('pdf', 'upload', 'filing') THEN 1 ELSE 0 END) AS files,
               COUNT(DISTINCT platform)                             AS channels,
               COUNT(DISTINCT format)                               AS formats,
               AVG(CASE WHEN source_type <> 'product' THEN sentiment_score END) AS avg_sentiment,
               MIN(CASE WHEN dated THEN published_at END)            AS date_min,
               MAX(CASE WHEN dated THEN published_at END)            AS date_max
        FROM docs""",

    "share_of_voice": """
        SELECT entity,
               entity = :company                                      AS is_company,
               COUNT(*)                                               AS mentions,
               COUNT(*) / SUM(COUNT(*)) OVER ()                       AS share,
               SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END) AS positive,
               SUM(CASE WHEN sentiment_label = 'neutral'  THEN 1 ELSE 0 END) AS neutral,
               SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END) AS negative,
               (SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END)
                - SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END)) / COUNT(*) AS net_sentiment
        FROM mentions WHERE source_type <> 'product'
        GROUP BY entity ORDER BY mentions DESC""",

    "sentiment_timeline": """
        WITH w AS (
            SELECT entity, CAST(date_trunc('week', published_at) AS DATE) AS week,
                   COUNT(*) AS mentions, AVG(sentiment_score) AS avg_sentiment
            FROM mentions WHERE dated AND source_type <> 'product'
            GROUP BY entity, CAST(date_trunc('week', published_at) AS DATE))
        SELECT entity, week, mentions, avg_sentiment,
               AVG(avg_sentiment) OVER (PARTITION BY entity ORDER BY week
                                        ROWS BETWEEN 3 PRECEDING AND CURRENT ROW) AS rolling_sentiment
        FROM w ORDER BY entity, week""",

    "trends": """
        WITH w AS (
            SELECT entity, CAST(date_trunc('week', published_at) AS DATE) AS week, COUNT(*) AS mentions
            FROM mentions WHERE dated AND source_type <> 'product'
            GROUP BY entity, CAST(date_trunc('week', published_at) AS DATE)),
        t AS (SELECT entity, week, mentions,
                     datediff(week, MIN(week) OVER (PARTITION BY entity)) / 7.0 AS t FROM w),
        stats AS (SELECT entity, COUNT(*) AS weeks,
                         covar_samp(t, mentions) / NULLIF(var_samp(t), 0) AS slope   -- least squares
                  FROM t GROUP BY entity),
        ranked AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY entity ORDER BY week DESC) AS rn FROM w),
        last AS (SELECT entity, week AS last_week, mentions AS last_count FROM ranked WHERE rn = 1),
        hist AS (SELECT entity, AVG(mentions) AS mu, STDDEV_SAMP(mentions) AS sd
                 FROM ranked WHERE rn > 1 GROUP BY entity)
        SELECT s.entity, s.weeks, s.slope, l.last_week, l.last_count,
               (l.last_count - h.mu) / NULLIF(h.sd, 0) AS zscore,
               COALESCE((l.last_count - h.mu) / NULLIF(h.sd, 0) > 2 AND l.last_count >= 3, false) AS spike
        FROM stats s JOIN last l ON s.entity = l.entity LEFT JOIN hist h ON s.entity = h.entity""",

    "rising_keywords": """
        WITH k AS (
            SELECT FLOOR(datediff((SELECT MAX(published_at) FROM docs WHERE dated), published_at) / 30)
                       AS period, kw
            FROM docs LATERAL VIEW explode(array_distinct(keywords)) x AS kw
            WHERE dated AND source_type <> 'product'),
        c AS (SELECT kw AS keyword, period, COUNT(*) AS count FROM k WHERE period <= 1
              GROUP BY kw, period),
        -- period 0 = last 30 days, period 1 = the 30 days before. LAG reads the previous period's row.
        p AS (SELECT keyword, period, count,
                     LAG(count, 1, 0) OVER (PARTITION BY keyword ORDER BY period DESC) AS prev_count
              FROM c)
        SELECT keyword, 'last 30 days' AS month, count, prev_count,
               (count - prev_count) / (prev_count + 1.0) AS growth
        FROM p WHERE period = 0 AND count >= 3
        ORDER BY growth DESC, count DESC LIMIT 40""",

    "distinctive_keywords": """
        WITH tf AS (SELECT entity, kw AS keyword, COUNT(*) AS tf
                    FROM mentions LATERAL VIEW explode(keywords) x AS kw GROUP BY entity, kw),
        df AS (SELECT keyword, COUNT(DISTINCT entity) AS df FROM tf GROUP BY keyword),
        n AS (SELECT COUNT(DISTINCT entity) AS n FROM tf),
        s AS (SELECT tf.entity, tf.keyword, tf.tf,
                     tf.tf * (LN((1 + n.n) / (1 + df.df)) + 1) AS score     -- TF x IDF
              FROM tf JOIN df ON tf.keyword = df.keyword CROSS JOIN n WHERE tf.tf >= 2)
        SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY entity ORDER BY score DESC) AS rank
                       FROM s) WHERE rank <= 15""",

    "aspect_matrix": """
        WITH a AS (SELECT entity, asp.term AS aspect, COUNT(*) AS docs, AVG(asp.score) AS avg_sentiment
                   FROM mentions LATERAL VIEW explode(aspects) x AS asp
                   WHERE source_type <> 'product' GROUP BY entity, asp.term),
        r AS (SELECT *, SUM(docs) OVER (PARTITION BY aspect) AS total,
                        COUNT(*) OVER (PARTITION BY aspect) AS n_entities FROM a)
        SELECT entity, aspect, docs, avg_sentiment FROM (
            SELECT *, DENSE_RANK() OVER (ORDER BY n_entities DESC, total DESC, aspect) AS rk
            FROM r WHERE docs >= 2) WHERE rk <= 30""",

    "aspect_evidence": """
        SELECT * FROM (
            SELECT entity, asp.term AS aspect, record_id, title, url, source_type, news_source,
                   asp.score AS score,
                   ROW_NUMBER() OVER (PARTITION BY entity, asp.term ORDER BY ABS(asp.score) DESC) AS rn
            FROM mentions LATERAL VIEW explode(aspects) x AS asp WHERE source_type <> 'product')
        WHERE rn <= 3""",

    "topics": """
        SELECT entity, t AS topic, COUNT(*) AS docs, AVG(sentiment_score) AS avg_sentiment
        FROM mentions LATERAL VIEW explode(ptopics) x AS t
        WHERE source_type <> 'product' GROUP BY entity, t""",

    # the 7 base topics (tagged by Spark job 1), still used by the SWOT rules
    "topics_base": """
        SELECT entity, t AS topic, COUNT(*) AS docs, AVG(sentiment_score) AS avg_sentiment
        FROM mentions LATERAL VIEW explode(topics) x AS t
        WHERE source_type <> 'product' GROUP BY entity, t""",

    # current catalogue = each product's latest price, from the latest run that saw this entity
    "prices": """
        WITH l AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY record_id ORDER BY observed_at DESC) AS rn,
                          MAX(run_id) OVER (PARTITION BY entity) AS last_run
                   FROM prices_h)
        SELECT entity, product_name, price, old_price,
               CASE WHEN old_price > price THEN ROUND(100 * (old_price - price) / old_price, 1) END
                   AS discount_pct,
               currency, url
        FROM l WHERE rn = 1 AND run_id = last_run""",

    # price history: LAG() reads the previous observation of the same product
    "price_changes": """
        WITH o AS (SELECT record_id, entity, product_name, url, price, currency, observed_at,
                          ROW_NUMBER() OVER (PARTITION BY record_id, run_id ORDER BY observed_at DESC) AS rr
                   FROM prices_h),
        h AS (SELECT *, LAG(price) OVER (PARTITION BY record_id ORDER BY observed_at) AS previous_price,
                        LAG(observed_at) OVER (PARTITION BY record_id ORDER BY observed_at) AS previous_at,
                        ROW_NUMBER() OVER (PARTITION BY record_id ORDER BY observed_at DESC) AS rn
              FROM o WHERE rr = 1)
        SELECT entity, product_name, url, previous_price, price,
               ROUND(100 * (price - previous_price) / previous_price, 1) AS change_pct,
               previous_at, observed_at, currency
        FROM h WHERE rn = 1 AND previous_price IS NOT NULL AND price <> previous_price
        ORDER BY ABS(price - previous_price) / previous_price DESC LIMIT 100""",

    "price_trend": """
        WITH d AS (SELECT entity, to_date(observed_at) AS day, record_id, price, old_price,
                          ROW_NUMBER() OVER (PARTITION BY record_id, to_date(observed_at)
                                             ORDER BY observed_at DESC) AS rn
                   FROM prices_h WHERE currency = :currency OR :currency = '')
        SELECT entity, day, COUNT(*) AS products,
               percentile_approx(price, 0.5) AS median_price,
               AVG(CASE WHEN old_price > price THEN 100 * (old_price - price) / old_price END) AS avg_discount_pct
        FROM d WHERE rn = 1 GROUP BY entity, day ORDER BY entity, day""",

    "sources": """
        SELECT COALESCE(news_source, domain) AS domain, source_type, COUNT(*) AS docs,
               AVG(sentiment_score) AS avg_sentiment
        FROM docs GROUP BY COALESCE(news_source, domain), source_type
        ORDER BY docs DESC LIMIT 60""",

    # Variety: how many documents each kind of source brought, and how they feel
    "source_mix": """
        SELECT source_type, platform, FIRST(format) AS format, COUNT(*) AS docs,
               AVG(CASE WHEN source_type <> 'product' THEN sentiment_score END) AS avg_sentiment,
               SUM(COALESCE(engagement, 0)) AS engagement
        FROM docs GROUP BY source_type, platform ORDER BY docs DESC""",

    # social media: posts, engagement and sentiment per platform and entity
    "social": """
        SELECT platform, entity, COUNT(*) AS posts, SUM(COALESCE(engagement, 0)) AS engagement,
               AVG(sentiment_score) AS avg_sentiment,
               SUM(CASE WHEN sentiment_label = 'positive' THEN 1 ELSE 0 END) AS positive,
               SUM(CASE WHEN sentiment_label = 'negative' THEN 1 ELSE 0 END) AS negative
        FROM mentions WHERE source_type IN ('social', 'video')
        GROUP BY platform, entity ORDER BY posts DESC""",

    # world map: publishers' countries (GDELT) and the entity each country talks about most
    "countries": """
        WITH c AS (SELECT country, COUNT(*) AS docs, AVG(sentiment_score) AS avg_sentiment
                   FROM docs WHERE country IS NOT NULL GROUP BY country),
        e AS (SELECT country, entity, ROW_NUMBER() OVER (PARTITION BY country ORDER BY COUNT(*) DESC) AS rk
              FROM mentions WHERE country IS NOT NULL GROUP BY country, entity)
        SELECT c.country, c.docs, c.avg_sentiment, e.entity AS top_entity
        FROM c LEFT JOIN e ON c.country = e.country AND e.rk = 1 ORDER BY c.docs DESC""",

    "evidence": """
        SELECT entity, record_id, title, url, source_type, news_source, published_at,
               sentiment_label, sentiment_score FROM (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY entity, sentiment_label
                                         ORDER BY ABS(sentiment_score) DESC, published_at DESC) AS rn
            FROM mentions WHERE source_type <> 'product')
        WHERE rn <= 6""",
}


METRIC_SQL = {
    # every point of every time series (financial figures: the yearly / quarterly ones)
    "metric_series": """
        SELECT source, entity, metric, date, value, unit FROM metrics_l
        WHERE source = 'sec_edgar' OR date >= date_sub(current_date(), :days)
        ORDER BY source, metric, entity, date""",

    # last value, last 30 days vs the 30 before, and a 30-day FORECAST by linear regression
    # (least squares on the last 60 days: value = intercept + slope * day, day 0 = last date)
    "metric_summary": """
        WITH m AS (SELECT * FROM metrics_l WHERE source <> 'sec_edgar'),
        last AS (SELECT source, entity, metric, MAX(date) AS last_date FROM m GROUP BY source, entity, metric),
        j AS (SELECT m.*, last.last_date, datediff(m.date, last.last_date) AS x
              FROM m JOIN last USING (source, entity, metric))
        SELECT source, entity, metric, FIRST(unit) AS unit, COUNT(*) AS points, MAX(last_date) AS last_date,
               MAX(CASE WHEN x = 0 THEN value END)                         AS last_value,
               AVG(CASE WHEN x > -30 THEN value END)                       AS avg_30d,
               AVG(CASE WHEN x <= -30 AND x > -60 THEN value END)          AS avg_prev_30d,
               100 * (AVG(CASE WHEN x > -30 THEN value END) / AVG(CASE WHEN x <= -30 AND x > -60 THEN value END) - 1)
                                                                           AS change_pct,
               regr_slope(CASE WHEN x > -60 THEN value END, CASE WHEN x > -60 THEN x END)     AS slope_per_day,
               GREATEST(0, regr_intercept(CASE WHEN x > -60 THEN value END, CASE WHEN x > -60 THEN x END)
                           + 15.5 * regr_slope(CASE WHEN x > -60 THEN value END, CASE WHEN x > -60 THEN x END))
                                                                           AS forecast_30d
        FROM j GROUP BY source, entity, metric ORDER BY source, metric, avg_30d DESC""",

    # official figures with their growth vs the same period one year before (LAG 1 year / 4 quarters)
    "financials": """
        SELECT entity, metric, date AS period_end, value, unit,
               ROUND(100 * (value / CASE WHEN metric LIKE '%_year'
                                         THEN LAG(value, 1) OVER (PARTITION BY entity, metric ORDER BY date)
                                         ELSE LAG(value, 4) OVER (PARTITION BY entity, metric ORDER BY date) END - 1), 1)
                   AS yoy_pct
        FROM metrics_l WHERE source = 'sec_edgar' ORDER BY entity, metric, date""",
}


def price_tables(prices, company):
    """Price index (median per entity vs the company) + product matching across competitors.
    Product names are matched with TF-IDF on character n-grams + cosine similarity."""
    if not prices:
        return [], []
    by_cur = {}
    for p in prices:
        by_cur[p.get("currency") or "?"] = by_cur.get(p.get("currency") or "?", 0) + 1
    main_cur = max(by_cur, key=by_cur.get)
    rows = [p for p in prices if (p.get("currency") or "?") == main_cur]
    ents = {}
    for p in rows:
        ents.setdefault(p["entity"], []).append(p)

    def median(v):
        v = sorted(v)
        n = len(v)
        return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2

    comp_median = median([p["price"] for p in ents.get(company, [])]) if ents.get(company) else None
    index = []
    for e, ps in ents.items():
        med = median([p["price"] for p in ps])
        disc = [p["discount_pct"] for p in ps if p.get("discount_pct")]
        index.append({"entity": e, "products": len(ps), "median_price": round(med, 2),
                      "avg_discount_pct": round(sum(disc) / len(disc), 1) if disc else None,
                      "index_vs_company": round(100 * med / comp_median, 1) if comp_median else None,
                      "currency": main_cur})
    matches = []
    mine = ents.get(company, [])
    if mine:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        names = [p["product_name"] for p in rows]
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5)).fit(names)
        a = vec.transform([p["product_name"] for p in mine])
        for e, ps in ents.items():
            if e == company:
                continue
            sim = cosine_similarity(a, vec.transform([p["product_name"] for p in ps]))
            for i, p in enumerate(mine):
                j = int(sim[i].argmax())
                if sim[i, j] >= 0.45:
                    q = ps[j]
                    matches.append({"company_product": p["product_name"], "company_price": p["price"],
                                    "entity": e, "competitor_product": q["product_name"],
                                    "competitor_price": q["price"],
                                    "gap_pct": round(100 * (q["price"] - p["price"]) / p["price"], 1),
                                    "similarity": round(float(sim[i, j]), 2)})
    return index, matches


NEW_COLUMNS = {"platform": "string", "format": "string", "engagement": "bigint", "country": "string"}


def read_lake(spark, pid):
    """The whole lake. mergeSchema: months written before a column existed (e.g. `platform`, added
    with the social connectors) are read with that column = null instead of failing."""
    lake = spark.read.option("mergeSchema", "true").parquet(hdfs.hdfs_uri(hdfs.lake_dir(pid)))
    for col, typ in NEW_COLUMNS.items():
        if col not in lake.columns:
            lake = lake.withColumn(col, F.lit(None).cast(typ))
    return lake.withColumn("platform", F.coalesce("platform", F.lit("website")))


ACCENTS = ("àáâäãåçèéêëìíîïñòóôöõùúûüýÿœæ", "aaaaaaceeeeiiiinooooouuuuyyoa")


def with_project_topics(docs, project):
    """Column ptopics = the topics of the PROJECT (made for its industry by Groq, chosen by the
    expert: pipeline/analysis/focus.py). Computed here, on the whole lake, at every analysis, so
    a topic the expert adds later also applies to the articles collected before.
    Each topic = one regex of its words, tested with RLIKE on the lowercased, accent-free text.
    Projects without their own topics keep the base topics tagged by Spark job 1."""
    from pipeline.analysis import focus
    defs = focus.chosen_topics(project)
    if not defs:
        return docs.withColumn("ptopics", F.col("topics"))
    text = F.translate(F.lower(F.concat_ws(" ", F.col("title"), F.col("text"))), *ACCENTS)
    tags = [F.when(text.rlike(rx), F.lit(d["label"])) for d in defs
            for rx in [focus.regex_of(d["words"])] if rx]
    return docs.withColumn("ptopics", F.filter(F.array(*tags), lambda x: x.isNotNull()))


def run(spark, project, run_id, processing_stats, progress=lambda pct, msg, **kw: None):
    pid = str(project["_id"])
    company = (project.get("company") or {}).get("name") or ""
    from pyspark.sql import Window
    from storage.schemas import TIME_RANGES
    days = TIME_RANGES.get(project.get("time_range", "6m"), 183)
    lake = read_lake(spark, pid)
    # time range of the project, and only the LATEST version of a page whose text changed
    latest = Window.partitionBy("record_id").orderBy(F.col("first_seen").desc())
    docs = (lake.filter(~F.col("dated") | F.col("source_type").isin("pdf", "upload")
                        | (F.col("published_at") >= F.date_sub(F.current_date(), days)))
                .withColumn("_rn", F.row_number().over(latest)).filter("_rn = 1").drop("_rn"))
    docs = with_project_topics(docs, project)
    docs.createOrReplaceTempView("docs")
    if hdfs.has_parquet(hdfs.prices_dir(pid)):
        prices_h = spark.read.parquet(hdfs.hdfs_uri(hdfs.prices_dir(pid)))
    else:   # no product found yet: an empty table with the right columns
        prices_h = spark.createDataFrame([], "record_id string, entity string, product_name string, url string, "
                                             "price double, old_price double, currency string, "
                                             "observed_at timestamp, run_id string, month string")
    prices_h = prices_h.filter(F.col("observed_at") >= F.date_sub(F.current_date(), days))
    prices_h.createOrReplaceTempView("prices_h")
    cur = prices_h.groupBy("currency").count().orderBy(F.desc("count")).first()
    main_currency = (cur["currency"] or "") if cur else ""
    spark.sql("SELECT d.*, e AS entity FROM docs d LATERAL VIEW explode(mentions) m AS e") \
         .createOrReplaceTempView("mentions")
    spark.catalog.cacheTable("docs")
    spark.catalog.cacheTable("mentions")

    names = set()
    for n in [company] + [c["name"] for c in project.get("competitors", [])]:
        names |= set(fold(n).split())
    for c in project.get("competitors", []) + [project.get("company") or {}]:
        for a in c.get("aliases", []) or []:
            names |= set(fold(a).split())

    results = {}
    tables_df = {}
    total = len(SQL)
    for i, (name, query) in enumerate(SQL.items()):
        args = {k: v for k, v in (("company", company), ("currency", main_currency)) if f":{k}" in query}
        df = spark.sql(query, args=args) if args else spark.sql(query)
        if name == "distinctive_keywords":
            df = df.filter(~F.col("keyword").isin(list(names)))
        if name in ("distinctive_keywords", "rising_keywords"):
            # filler words of other languages, left in texts stored before the stopword fix
            from pipeline.analysis.chart_planner import _foreign_stopwords
            df = df.filter(~F.col("keyword").isin(sorted(_foreign_stopwords())))
        tables_df[name] = df
        results[name] = rows_of(df)
        progress(73 + int(12 * (i + 1) / total), f"Comparing the brands: step {i + 1} of {total}", tech=f"{name}: " + f"Spark SQL, {len(results[name])} rows")

    # -------- structured data: the numbers collected by the open-data connectors
    if hdfs.has_parquet(hdfs.metrics_dir(pid)):
        last = Window.partitionBy("record_id").orderBy(F.col("fetched_at").desc())
        (spark.read.parquet(hdfs.hdfs_uri(hdfs.metrics_dir(pid)))
              .withColumn("_rn", F.row_number().over(last)).filter("_rn = 1").drop("_rn")
              .createOrReplaceTempView("metrics_l"))
        for name, query in METRIC_SQL.items():
            df = spark.sql(query, args={"days": days}) if ":days" in query else spark.sql(query)
            tables_df[name] = df
            results[name] = rows_of(df)
            progress(85, "Comparing the brands: last checks", tech=f"{name}: " + f"Spark SQL, {len(results[name])} rows")
    else:
        for name in METRIC_SQL:
            results[name] = []

    kpi = results["kpis"][0] if results["kpis"] else {}
    kpi["mentions"] = sum(r["mentions"] for r in results["share_of_voice"])
    kpi["duplicates_removed"] = processing_stats.get("exact_duplicates", 0) + \
        processing_stats.get("near_duplicates", 0)
    kpi["raw_records"] = processing_stats.get("raw", 0)
    kpi["by_lang"] = processing_stats.get("by_lang", {})
    kpi["new_this_run"] = processing_stats.get("clean", 0)
    kpi["already_stored"] = processing_stats.get("already_stored", 0)
    kpi["price_observations"] = processing_stats.get("price_observations", 0)
    results["kpis"] = [kpi]

    results["price_index"], results["price_matches"] = price_tables(results["prices"], company)
    results["swot"] = swot_rules.build(project, results)
    results["alerts"] = alert_rules.evaluate(project, results)
    aspect_evidence = results.pop("aspect_evidence")
    tables_df.pop("aspect_evidence")

    # -------- write: Spark tables as Parquet, Python-made tables as JSON, everything into MongoDB
    for name, df in tables_df.items():
        if name == "kpis":
            continue
        df.coalesce(1).write.mode("overwrite").parquet(hdfs.hdfs_uri(hdfs.result_dir(pid, run_id, name)))
    for name in ("kpis", "price_index", "price_matches", "swot", "alerts"):
        hdfs.client().write(hdfs.result_dir(pid, run_id, name) + ".json",
                            data=json.dumps(results[name], ensure_ascii=False).encode("utf-8"),
                            overwrite=True)
    for name, rows in results.items():
        mongo.save_result(pid, run_id, name, rows)
    mongo.save_result(pid, run_id, "aspect_evidence", aspect_evidence)
    spark.catalog.clearCache()
    progress(86, f"{len(results['swot'])} strengths & weaknesses, {len(results['alerts'])} alerts",
             tech=f"{len(results)} results tables saved (HDFS + MongoDB)")
    return results
