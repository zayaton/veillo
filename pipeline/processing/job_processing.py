"""SPARK JOB 1: cleaning, integration, deduplication and NLP enrichment.

    HDFS raw JSONL (every connector, every format)  --(read with ONE explicit schema)-->  DataFrame
      1. cleaning      : empty/short texts removed, whitespace normalised, dates parsed, prices parsed
      2. time filter   : dated items older than the project's time range are dropped
      3. exact dedup   : dropDuplicates on record_id, then on a hash of the normalised text
      3b. price history: every product price of this run is APPENDED to prices/ (time series)
      3c. INCREMENTAL  : left anti-join with the lake: texts already stored by an earlier run are
                         dropped, so only NEW documents (and pages whose text changed) go further
      4. near dedup    : MinHash LSH on word 3-gram shingles, Jaccard similarity >= 0.8
      5. enrichment    : language, preprocessing, sentiment, entities, aspects, topics, mentions
                         (rdd.mapPartitions: NLP models are loaded ONCE per partition, not per row)
    --> APPENDED to the cumulative HDFS lake (Parquet, partitioned by month)
        + upserted into MongoDB `documents` (full-text search)
      6. metrics       : the NUMBERS (Wikipedia pageviews, revenue, uploaded columns) are typed and
                         appended to their own table, metrics/ (structured data next to the texts)

Variety: a Reddit post, a PDF annual report, a GDELT article and a YouTube comment arrive in
different formats, but every connector already filled the same raw fields, so ONE job cleans and
enriches them all. Only the minimum text length depends on the source type (a post is short).

Continuous storage: a monitored project runs every day or week. Re-processing the whole history
each time would waste hours of NLP; with the anti-join, a daily run only enriches what is new.

Spark is LAZY: every transformation above only adds a step to a plan (a DAG); nothing runs until an
ACTION (count, write, collect). The data is split into PARTITIONS, each processed by one task on one
core of the Spark worker, in parallel.
"""
import functools
import re

from pyspark.sql import functions as F
from pyspark.sql import types as T
from pyspark.ml.feature import RegexTokenizer, NGram, HashingTF, MinHashLSH

from pipeline import config
from storage import hdfs
from storage.schemas import spark_raw_schema, spark_clean_schema, spark_metric_schema, TIME_RANGES

PRICE_CHARS = re.compile(r"[^\d.,]")


def parse_price(value):
    """'1 299,00 €' -> 1299.0 ; '1,299.00' -> 1299.0 ; '299' -> 299.0"""
    if value is None:
        return None
    s = PRICE_CHARS.sub("", str(value))
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):       # 1.299,00 (European)
            s = s.replace(".", "").replace(",", ".")
        else:                                 # 1,299.00 (English)
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", ".") if len(tail) in (1, 2) else s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if 0 < v < 10_000_000 else None


# ----------------------------------------------------------------------------------------------
# Enrichment: runs ON THE SPARK WORKERS, one call per partition
# ----------------------------------------------------------------------------------------------
def enrich_partition(rows, ctx):
    from pipeline.processing.nlp import language, preprocess, sentiment, entities

    matcher = entities.build_matcher(ctx["entities"])
    allowed_langs = set(ctx["languages"])
    for r in rows:
        title = r["title"] or ""
        text = preprocess.normalize_text(r["text"])[:config.MAX_TEXT_CHARS]
        full = (title + ". " + text) if title and not text.startswith(title) else text
        lang = language.detect(full, r["lang_hint"])
        if lang not in allowed_langs:
            continue
        nlp = entities.spacy_model(lang)
        doc = nlp(text[:60_000])
        if lang == "en":
            _, keywords = preprocess.english(text[:60_000])
        else:
            _, keywords = preprocess.french(doc)
        ents = entities.named_entities(doc)
        is_product = r["source_type"] == "product"
        asp = [] if is_product else entities.aspects(doc)
        batch = [full[:5000]] + [s[:1000] for _, s in asp]
        preds = sentiment.predict(batch, lang)
        doc_label, doc_score = preds[0]
        aspect_scores = {}
        for (term, _), (_, s) in zip(asp, preds[1:]):
            aspect_scores.setdefault(term, []).append(s)
        aspects = [(t, round(sum(v) / len(v), 4)) for t, v in aspect_scores.items()]
        mentions = entities.find_mentions(full, matcher)
        if r["owner"] and r["owner"] not in mentions:
            mentions.append(r["owner"])           # a page of X's own site is about X
        yield (r["record_id"], r["project_id"], r["run_id"], r["source_type"], r["url"],
               r["domain"], r["owner"], title or None, text, r["news_source"],
               r["published_ts"], bool(r["dated"]), lang, int(r["copies"] or 1),
               mentions, doc_label, float(doc_score), ents, aspects,
               keywords[:400], entities.topics(full),
               r["product_name"], r["price_num"], r["old_price_num"], r["currency"],
               r["text_hash"], r["fetch_ts"], bool(ctx["baseline"]),
               r["platform"], r["format"], r["engagement_num"], r["country"])


def write_documents_partition(rows, mongo_uri):
    """Runs on the workers: each partition writes its own documents into MongoDB."""
    import os
    from pymongo import MongoClient
    client = MongoClient(mongo_uri or os.environ.get("MONGO_URI"))
    from pymongo import ReplaceOne
    coll = client.get_default_database().documents
    batch = []
    for r in rows:
        d = r.asDict(recursive=True)
        d["language"] = "french" if d["lang"] == "fr" else "english"
        d["aspects"] = [a["term"] for a in (d.get("aspects") or [])]
        d.pop("keywords", None)
        # upsert: the collection keeps the whole history; a changed page replaces its old version
        batch.append(ReplaceOne({"project_id": d["project_id"], "record_id": d["record_id"]}, d, upsert=True))
        if len(batch) >= 200:
            coll.bulk_write(batch, ordered=False)
            batch = []
    if batch:
        coll.bulk_write(batch, ordered=False)
    client.close()


def process_metrics(spark, pid, run_id, progress):
    """Structured numbers: typed, then APPENDED to metrics/ (Parquet by month). The same point
    collected again (e.g. yesterday's pageviews, re-read today) keeps the same record_id: Spark
    job 2 keeps only its latest value with ROW_NUMBER()."""
    if not hdfs.has_raw_metrics(pid, run_id):
        return 0
    m = (spark.read.schema(spark_metric_schema())
         .json(hdfs.hdfs_uri(hdfs.raw_dir(pid, run_id)) + "/metrics/*.jsonl")
         .withColumn("value", F.col("value").cast("double"))
         .withColumn("date", F.to_date("date"))
         .withColumn("fetched_at", F.to_timestamp("fetched_at"))
         .filter(F.col("value").isNotNull() & F.col("date").isNotNull())
         .dropDuplicates(["record_id"])
         .withColumn("month", F.date_format("date", "yyyy-MM")))
    n = m.count()
    if n:
        m.repartition("month").write.mode("append").partitionBy("month").parquet(hdfs.hdfs_uri(hdfs.metrics_dir(pid)))
    progress(53, f"{n} figures saved (public interest, revenue, your files)", tech=f"appended to HDFS {hdfs.metrics_dir(pid)}")
    return n


def run(spark, project, run_id, progress=lambda pct, msg, **kw: None, baseline=False):
    """baseline=True for the project's first collection (its documents are the starting point)."""
    pid = str(project["_id"])
    stats = {}
    lake_path = hdfs.lake_dir(pid)
    lake_uri = hdfs.hdfs_uri(lake_path)

    # ---------------------------------------------------------------- read
    raw = spark.read.schema(spark_raw_schema()).json(hdfs.hdfs_uri(hdfs.raw_dir(pid, run_id)) + "/*.jsonl")
    stats["raw"] = raw.count()
    by_src = {r["platform"] or "website": r["count"] for r in raw.groupBy("platform").count().collect()}
    progress(52, f"{stats['raw']} items to read", tech="Spark read from HDFS · " +
             ", ".join(f"{k} {v}" for k, v in sorted(by_src.items(), key=lambda x: -x[1])))
    stats["metrics"] = process_metrics(spark, pid, run_id, progress)

    # ---------------------------------------------------------------- 1. cleaning
    # minimum text length per source type: a map column {'page': 200, 'social': 20, ...}
    lengths = F.create_map(*[x for k, v in config.MIN_TEXT_CHARS.items() for x in (F.lit(k), F.lit(v))])
    min_len = F.coalesce(lengths[F.col("source_type")], F.lit(25))
    parse_price_udf = F.udf(parse_price, T.DoubleType())
    df = (raw
          .withColumn("text", F.trim(F.regexp_replace("text", r"[ \t  ]+", " ")))
          .withColumn("title", F.trim(F.regexp_replace("title", r"\s+", " ")))
          .filter(F.col("text").isNotNull() & (F.length("text") >= min_len))
          .withColumn("pub_ts", F.to_timestamp("published_at"))
          .withColumn("fetch_ts", F.to_timestamp("fetched_at"))
          .withColumn("dated", F.col("pub_ts").isNotNull())
          .withColumn("published_ts", F.coalesce("pub_ts", "fetch_ts"))
          .withColumn("engagement_num", F.col("engagement").cast("long"))
          .withColumn("platform", F.coalesce("platform", F.lit("website")))
          .withColumn("price_num", parse_price_udf("price"))
          .withColumn("old_price_num", parse_price_udf("old_price")))

    # ---------------------------------------------------------------- 2. time-range filter
    days = TIME_RANGES.get(project.get("time_range", "6m"), 183)
    # documents (PDF reports, uploaded files) are kept whatever their date: a 2-year-old annual
    # report is still useful background, it is not "news"
    df = df.filter(~F.col("dated") | F.col("source_type").isin("pdf", "upload")
                   | (F.col("pub_ts") >= F.date_sub(F.current_date(), days)))
    stats["after_cleaning"] = df.count()

    # ---------------------------------------------------------------- 3. exact duplicates
    df = (df.dropDuplicates(["record_id"])
            .withColumn("text_hash", F.sha1(F.lower(F.regexp_replace("text", r"[^\p{L}\p{N}]+", " "))))
            .dropDuplicates(["source_type", "text_hash"]))
    df = df.cache()
    after_exact = df.count()
    stats["exact_duplicates"] = stats["after_cleaning"] - after_exact
    progress(55, f"{stats['after_cleaning']} kept after cleaning, {stats['exact_duplicates']} copies set aside")

    # ---------------------------------------------------------------- 3b. price history (append)
    # Every price of every run is kept: two runs = two points of each product's price curve.
    obs = (df.filter((F.col("source_type") == "product") & F.col("price_num").isNotNull()
                     & F.col("owner").isNotNull())
             .select("record_id", F.col("owner").alias("entity"), "product_name", "url",
                     F.col("price_num").alias("price"), F.col("old_price_num").alias("old_price"),
                     "currency", F.col("fetch_ts").alias("observed_at"), "run_id")
             .withColumn("month", F.date_format("observed_at", "yyyy-MM")))
    stats["price_observations"] = obs.count()
    if stats["price_observations"]:
        obs.coalesce(1).write.mode("append").partitionBy("month").parquet(hdfs.hdfs_uri(hdfs.prices_dir(pid)))
    progress(56, f"{stats['price_observations']} prices added to the price history", tech=f"HDFS {hdfs.prices_dir(pid)}")

    # ---------------------------------------------------------------- 3c. incremental: only what is new
    # LEFT ANTI JOIN = keep the rows of df that have NO match in the lake. The key is the hash of the
    # text: an article already stored, an unchanged page, or the same text under another URL is skipped.
    stats["already_stored"] = 0
    if hdfs.has_parquet(lake_path):
        known = spark.read.parquet(lake_uri).select("text_hash").distinct()
        before = after_exact
        df = df.join(F.broadcast(known) if known.count() < 200_000 else known, "text_hash", "left_anti").cache()
        after_exact = df.count()
        stats["already_stored"] = before - after_exact
        progress(57, f"{stats['already_stored']} already read last time, {after_exact} new to read",
                 tech="incremental: anti-join on the lake")
    stats["new"] = after_exact

    # ---------------------------------------------------------------- 4. near duplicates (MinHash LSH)
    # Jaccard(A,B) = |shingles(A) ∩ shingles(B)| / |shingles(A) ∪ shingles(B)|
    # MinHash estimates it with k hash functions without comparing all n² pairs: similar texts get
    # the same min-hash values with high probability, so LSH only compares texts sharing a bucket.
    texts = df.filter(F.col("source_type") != "product").select("record_id",
                                                                F.lower("text").alias("text_lc"))
    tok = RegexTokenizer(inputCol="text_lc", outputCol="words", pattern=r"[^\p{L}\p{N}]+",
                         minTokenLength=2)
    shingles = NGram(n=config.SHINGLE_SIZE, inputCol="words", outputCol="shingles")
    htf = HashingTF(inputCol="shingles", outputCol="features", numFeatures=1 << 18, binary=True)
    feat = htf.transform(shingles.transform(tok.transform(texts))) \
              .filter(F.size("shingles") > 0).select("record_id", "features").cache()
    copies = None
    near = 0
    if feat.count() > 1:
        lsh = MinHashLSH(inputCol="features", outputCol="hashes", numHashTables=5, seed=42).fit(feat)
        pairs = (lsh.approxSimilarityJoin(feat, feat, 1 - config.JACCARD_DUP_THRESHOLD, distCol="dist")
                 .select(F.col("datasetA.record_id").alias("keep"),
                         F.col("datasetB.record_id").alias("drop"))
                 .filter(F.col("keep") < F.col("drop")))
        to_drop = pairs.select(F.col("drop").alias("record_id")).distinct()
        copies = pairs.groupBy(F.col("keep").alias("record_id")).agg(F.countDistinct("drop").alias("n"))
        df = df.join(to_drop, "record_id", "left_anti")
        near = to_drop.count()
    stats["near_duplicates"] = near
    if copies is not None:
        df = df.join(copies, "record_id", "left").withColumn("copies", F.coalesce(F.col("n") + 1, F.lit(1)))
    else:
        df = df.withColumn("copies", F.lit(1))
    progress(60, f"{near} articles published in several places grouped together", tech="MinHash LSH")

    # ---------------------------------------------------------------- 5. NLP enrichment
    entities_list = []
    company = project.get("company") or {}
    if company.get("name"):
        entities_list.append((company["name"], company.get("aliases", [])))
    for c in project.get("competitors", []):
        entities_list.append((c["name"], c.get("aliases", [])))
    ctx = {"entities": entities_list, "languages": project.get("languages") or ["en", "fr"],
           "baseline": baseline}

    if after_exact == 0:
        stats.update(clean=0, by_lang={}, by_source={})
        progress(70, "Nothing new since the last update")
        df.unpersist()
        feat.unpersist()
        return stats

    n_parts = max(4, min(16, after_exact // 40 + 1))
    enriched = df.repartition(n_parts).rdd.mapPartitions(functools.partial(enrich_partition, ctx=ctx))
    clean = (spark.createDataFrame(enriched, spark_clean_schema())
             .withColumn("month", F.date_format("published_at", "yyyy-MM")))
    progress(62, "Finding who is cited and the tone of each text", tech=f"NLP on {n_parts} partitions (language, sentiment, entities, aspects)")
    # APPEND to the cumulative lake. repartition("month") = one file per month per run (no tiny files).
    clean.repartition("month").write.mode("append").partitionBy("month").parquet(lake_uri)   # ACTION
    df.unpersist()
    feat.unpersist()

    clean = spark.read.parquet(lake_uri).filter(F.col("run_id") == run_id).cache()
    stats["clean"] = clean.count()
    stats["by_lang"] = {r["lang"]: r["count"] for r in clean.groupBy("lang").count().collect()}
    stats["by_source"] = {r["source_type"]: r["count"] for r in clean.groupBy("source_type").count().collect()}
    progress(70, f"{stats['clean']} new articles and pages understood", tech="appended to the HDFS lake (Parquet, by month)")

    # ---------------------------------------------------------------- copy to MongoDB (full-text)
    import os
    mongo_uri = os.environ.get("MONGO_URI")
    clean.drop("keywords", "month").foreachPartition(
        functools.partial(write_documents_partition, mongo_uri=mongo_uri))
    clean.unpersist()
    progress(72, "New texts added to the search", tech="MongoDB text index")
    return stats
