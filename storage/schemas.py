"""The contract between every part of Veillo.

A raw record (written by the acquisition stage), a clean record (written by Spark job 1) and the
results tables (written by Spark job 2) are described ONCE here. If the kitchen (pipeline) and the
dining room (website) disagree on a field name, everything breaks, so nobody hard-codes field names
anywhere else.
"""

# ---------------------------------------------------------------------------------------------
# 1. RAW RECORD: one TEXT collected by any connector (a page, a product, a news item, a PDF, a
#    social post, a video, a filing, a row of an uploaded file...). Whatever the original format
#    (HTML, XML, JSON, PDF, CSV...), every connector fills the SAME fields: this is what lets one
#    Spark job process all the sources together.
#    Stored as JSON Lines in HDFS: /veillo/projects/<pid>/raw/<run_id>/<connector>.jsonl
# ---------------------------------------------------------------------------------------------
RAW_FIELDS = {
    "record_id": "sha1 of the canonical URL (+ product name for products)",
    "project_id": "MongoDB id of the project",
    "run_id": "id of the collection run (one project can be run several times)",
    "source_type": "page | product | news | pdf | social | video | filing | upload",
    "platform": "where it comes from: website, google_news, site_rss, gdelt, youtube, reddit, mastodon, "
                "bluesky, telegram, hackernews, lemmy, sec_edgar, file",
    "format": "original format: html, xml, json, pdf, docx, csv, xlsx...",
    "url": "canonical URL of the item",
    "domain": "host name, e.g. www.example.com",
    "owner": "entity owning the site (the expert's company or a competitor), or null",
    "fetched_at": "ISO-8601 date when we downloaded it",
    "published_at": "ISO-8601 publication date if found, else null",
    "title": "title of the page / article / product",
    "text": "main text (boilerplate removed)",
    "author": "author if found",
    "lang_hint": "language declared by the page (<html lang>) or the feed",
    "query": "for news: the search query that found it",
    "news_source": "for news: the publisher (Le Monde, Reuters...)",
    "product_name": "for products",
    "price": "for products: raw price string as found",
    "old_price": "for products: raw 'was' price string as found",
    "currency": "for products: ISO currency code",
    "engagement": "likes + shares + comments (social), views (videos), rating (uploaded reviews)",
    "country": "country of the publisher (GDELT news), e.g. 'United States'",
}

# ---------------------------------------------------------------------------------------------
# 1b. RAW METRIC: one NUMBER at one date (structured data, not text): Wikipedia pageviews, revenue
#     from SEC filings, numeric columns of an uploaded file.
#     /veillo/projects/<pid>/raw/<run_id>/metrics/<connector>.jsonl
# ---------------------------------------------------------------------------------------------
METRIC_FIELDS = {
    "record_id": "sha1 of source|entity|metric|date (the same point collected twice = one point)",
    "project_id": "", "run_id": "",
    "source": "wikipedia | sec_edgar | upload",
    "entity": "the company or competitor it is about",
    "metric": "pageviews, revenue_year, revenue_quarter, net_income_year, or an uploaded column name",
    "date": "YYYY-MM-DD (day of the views, end of the fiscal period...)",
    "value": "the number (string in raw, double after Spark)",
    "unit": "views, USD, CHF...",
    "label": "where exactly: the Wikipedia article, the XBRL concept, the file name",
    "fetched_at": "",
}


def spark_metric_schema():
    from pyspark.sql.types import StructType, StructField, StringType
    return StructType([StructField(name, StringType(), True) for name in METRIC_FIELDS])


def spark_raw_schema():
    """Explicit Spark schema for raw JSON (Spark does not have to guess the types)."""
    from pyspark.sql.types import StructType, StructField, StringType
    return StructType([StructField(name, StringType(), True) for name in RAW_FIELDS])


# ---------------------------------------------------------------------------------------------
# 2. CLEAN RECORD: a raw record after cleaning, deduplication and NLP enrichment (Spark job 1).
#    Stored as Parquet in the project's CUMULATIVE store, partitioned by month of publication:
#    /veillo/projects/<pid>/lake/month=YYYY-MM/   (each run APPENDS only what is new)
# ---------------------------------------------------------------------------------------------
CLEAN_FIELDS = {
    "record_id": "same as raw",
    "project_id": "same as raw",
    "run_id": "same as raw",
    "source_type": "page | product | news | pdf | social | video | filing | upload",
    "platform": "same as raw", "format": "same as raw",
    "url": "", "domain": "", "owner": "", "title": "", "text": "cleaned text",
    "news_source": "",
    "published_at": "timestamp (publication date, or fetch date when unknown)",
    "dated": "true if published_at is a real publication date",
    "lang": "en | fr",
    "copies": "number of near-duplicate copies merged into this record (MinHash LSH)",
    "mentions": "list of entities (company / competitors) mentioned or owning the page",
    "sentiment_label": "positive | neutral | negative",
    "sentiment_score": "float in [-1, 1] = P(positive) - P(negative)",
    "entities": "named entities, 'LABEL:text' (ORG, PER, LOC, PRODUCT, MISC)",
    "aspects": "list of {term, score}: aspect and the sentiment of the sentences that contain it",
    "keywords": "content lemmas (stop words removed) used for keyword trends",
    "topics": "topics detected: pricing, product, market, people, partnership, legal, finance",
    "product_name": "", "price": "float", "old_price": "float", "currency": "",
    "text_hash": "sha1 of the normalised text: a record already in the lake with the same hash is not added again",
    "first_seen": "timestamp when Veillo first collected this version of the text",
    "baseline": "true if it came from the project's FIRST collection (the starting point, not a new event)",
    "engagement": "long: likes/shares/comments/views (social, videos), null otherwise",
    "country": "publisher's country (GDELT), null otherwise",
    "month": "partition column YYYY-MM (from published_at): a report on one week only reads 1-2 months",
}

# ---------------------------------------------------------------------------------------------
# 2b. PRICE OBSERVATION: every product price seen by every run (price history, never deduplicated
#     across runs: two runs = two points of the time series).
#     /veillo/projects/<pid>/prices/month=YYYY-MM/
# ---------------------------------------------------------------------------------------------
PRICE_FIELDS = ["record_id", "entity", "product_name", "url", "price", "old_price", "currency",
                "observed_at", "run_id", "month"]


def spark_clean_schema():
    from pyspark.sql.types import (StructType, StructField, StringType, DoubleType, ArrayType,
                                   TimestampType, BooleanType, IntegerType, LongType)
    s = StringType()
    return StructType([
        StructField("record_id", s), StructField("project_id", s), StructField("run_id", s),
        StructField("source_type", s), StructField("url", s), StructField("domain", s),
        StructField("owner", s), StructField("title", s), StructField("text", s),
        StructField("news_source", s),
        StructField("published_at", TimestampType()), StructField("dated", BooleanType()),
        StructField("lang", s), StructField("copies", IntegerType()),
        StructField("mentions", ArrayType(s)),
        StructField("sentiment_label", s), StructField("sentiment_score", DoubleType()),
        StructField("entities", ArrayType(s)),
        StructField("aspects", ArrayType(StructType([StructField("term", s),
                                                     StructField("score", DoubleType())]))),
        StructField("keywords", ArrayType(s)),
        StructField("topics", ArrayType(s)),
        StructField("product_name", s), StructField("price", DoubleType()),
        StructField("old_price", DoubleType()), StructField("currency", s),
        StructField("text_hash", s), StructField("first_seen", TimestampType()),
        StructField("baseline", BooleanType()),
        StructField("platform", s), StructField("format", s),
        StructField("engagement", LongType()), StructField("country", s),
    ])


# ---------------------------------------------------------------------------------------------
# 3. RESULTS TABLES: computed by Spark job 2 (Spark SQL) + SWOT/alert rules.
#    Stored as Parquet in HDFS (/veillo/projects/<pid>/results/<run_id>/<table>/)
#    AND copied into MongoDB collection `results` so the dashboard reads them instantly.
# ---------------------------------------------------------------------------------------------
RESULT_TABLES = {
    "kpis": ["documents", "sources", "news", "pages", "products", "mentions", "duplicates_removed",
             "avg_sentiment", "date_min", "date_max"],
    "share_of_voice": ["entity", "is_company", "mentions", "share", "positive", "neutral",
                       "negative", "net_sentiment"],
    "sentiment_timeline": ["entity", "week", "mentions", "avg_sentiment", "rolling_sentiment"],
    "trends": ["entity", "weeks", "slope", "last_week", "last_count", "zscore", "spike"],
    "rising_keywords": ["keyword", "month", "count", "prev_count", "growth"],
    "distinctive_keywords": ["entity", "keyword", "tf", "score", "rank"],
    "aspect_matrix": ["entity", "aspect", "docs", "avg_sentiment"],
    "topics": ["entity", "topic", "docs", "avg_sentiment"],
    "prices": ["entity", "product_name", "price", "old_price", "discount_pct", "currency", "url"],
    "price_index": ["entity", "products", "median_price", "avg_discount_pct", "index_vs_company"],
    "price_changes": ["entity", "product_name", "url", "previous_price", "price", "change_pct",
                      "previous_at", "observed_at", "currency"],
    "price_trend": ["entity", "day", "products", "median_price", "avg_discount_pct"],
    "price_matches": ["company_product", "company_price", "entity", "competitor_product",
                      "competitor_price", "gap_pct", "similarity"],
    "sources": ["domain", "source_type", "docs", "avg_sentiment"],
    "source_mix": ["source_type", "platform", "format", "docs", "avg_sentiment", "engagement"],
    "social": ["platform", "entity", "posts", "engagement", "avg_sentiment", "positive", "negative"],
    "countries": ["country", "docs", "avg_sentiment", "top_entity"],
    "metric_series": ["source", "entity", "metric", "date", "value", "unit"],
    "metric_summary": ["source", "entity", "metric", "unit", "points", "last_date", "last_value",
                       "avg_30d", "avg_prev_30d", "change_pct", "forecast_30d", "slope_per_day"],
    "financials": ["entity", "metric", "period_end", "value", "unit", "yoy_pct"],
    "evidence": ["entity", "record_id", "title", "url", "source_type", "news_source",
                 "published_at", "sentiment_label", "sentiment_score"],
    "swot": ["quadrant", "title", "detail", "metric", "evidence"],
    "alerts": ["severity", "rule", "entity", "message", "evidence"],
}

# MongoDB collections
COLLECTIONS = {
    "users": "accounts: email, name, password_hash",
    "projects": "the expert's projects: form fields, urls, status, progress, last_run_id",
    "jobs": "the queue between the website and the pipeline worker",
    "documents": "clean texts with a full-text index (keyword search)",
    "results": "one document per (project, run, table) with the rows of that table",
    "reports": "one document per (project, frequency, period): indicator values + previous period",
}

# What the expert wants to achieve: drives the indicators suggested on the Indicators page.
OBJECTIVES = {
    "reputation": "Brand reputation & opinions",
    "pricing": "Pricing & promotions",
    "launches": "Product launches & innovation",
    "market": "Market presence & trends",
    "risks": "Risks & crises",
    "corporate": "Partnerships, M&A & hiring",
}
# Continuous collection (how often the worker collects again) and report period
COLLECT_FREQUENCIES = {"once": "Once", "daily": "Every day", "weekly": "Every week"}
REPORT_FREQUENCIES = {"daily": "Daily", "weekly": "Weekly"}

# Values used by the project form
REGIONS = {
    # region -> list of (Google News language, country, edition id)
    "global": [("en-US", "US", "US:en"), ("fr", "FR", "FR:fr")],
    "france": [("fr", "FR", "FR:fr")],
    "morocco": [("fr", "MA", "MA:fr"), ("en-US", "US", "US:en")],
    "europe": [("en-GB", "GB", "GB:en"), ("fr", "FR", "FR:fr")],
    "usa": [("en-US", "US", "US:en")],
    "uk": [("en-GB", "GB", "GB:en")],
    "canada": [("en-CA", "CA", "CA:en"), ("fr-CA", "CA", "CA:fr")],
}
REGION_LABELS = {"global": "Global", "france": "France", "morocco": "Morocco", "europe": "Europe",
                 "usa": "United States", "uk": "United Kingdom", "canada": "Canada"}
TOPICS = {"pricing": "Pricing strategy", "product": "Product innovation", "market": "Market trends",
          "people": "People & hiring", "partnership": "Partnerships & M&A",
          "legal": "Legal & risks", "finance": "Financial results"}
TIME_RANGES = {"1m": 31, "3m": 92, "6m": 183, "12m": 365}
