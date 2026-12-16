# Data formats

The single source of truth is `storage/schemas.py`. This page explains it in plain words.
Examples of every format are in `data/samples/`.

## 1. Raw record (HDFS, JSON Lines)

`/veillo/projects/<project_id>/raw/<run_id>/<source>.jsonl` (pages, products, news, gdelt, pdf, uploads, youtube, reddit,
mastodon, bluesky, telegram, hackernews, lemmy, sec_edgar), one JSON object per line, all fields are strings
(the raw data is kept exactly as collected). The original PDFs are kept next to them in `raw/<run_id>/files/`, and the
expert's uploaded files in `/veillo/projects/<project_id>/uploads/`. Whatever the format (HTML, RSS/Atom XML, JSON API,
PDF, DOCX, CSV, XLSX), every connector produces this same record: that is how Variety is handled.

| Field | Meaning |
|---|---|
| record_id | SHA-1 of `source_type|url|product_name` (stable id, used for deduplication) |
| project_id, run_id | which project and which run |
| source_type | `page`, `product`, `news`, `pdf`, `social`, `video`, `filing` or `upload` |
| platform | `website`, `google_news`, `site_rss`, `gdelt`, `youtube`, `reddit`, `mastodon`, `bluesky`, `telegram`, `hackernews`, `lemmy`, `sec_edgar`, `file` |
| format | original format: `html`, `xml`, `json`, `pdf`, `docx`, `csv`, `xlsx`, `txt` |
| engagement | likes + shares + comments (views for videos), when the platform gives them |
| country | publisher country (GDELT) |
| url, domain | where it comes from |
| owner | the entity owning the site (company or competitor) when the expert said so |
| fetched_at / published_at | ISO-8601 dates (published_at may be empty) |
| title, text, author | scraped content |
| lang_hint | language declared by the page or the feed |
| query, news_source | for news: the search query and the publisher |
| product_name, price, old_price, currency | for products (raw strings, e.g. `"1 299,00"`) |

## 1b. Metric record (HDFS, JSON Lines)

Numbers that are not texts: `raw/<run_id>/metrics/<source>.jsonl` (Wikipedia pageviews, SEC EDGAR revenue and net income,
numeric columns of uploaded CSV/Excel files). Fields: `source, entity, metric, date, value, unit, period`.
Spark job 1 appends them to the metrics lake `/veillo/projects/<project_id>/metrics/` (Parquet, partitioned by `month=`).

## 2. Clean record (HDFS, Parquet)

`/veillo/projects/<project_id>/clean/<run_id>/`, written by Spark job 1. Typed columns:

| Field | Type | Meaning |
|---|---|---|
| published_at | timestamp | publication date, or fetch date when unknown |
| dated | boolean | true when published_at is a real publication date (used for time series) |
| lang | string | `en` or `fr` |
| copies | int | how many near-duplicate texts were merged into this one |
| mentions | array<string> | entities named in the text (+ the owner of the site) |
| sentiment_label / sentiment_score | string / double | positive-neutral-negative, score = P(pos) − P(neg) ∈ [−1, 1] |
| entities | array<string> | `ORG:Decathlon`, `PER:…`, `LOC:…`, `PRODUCT:…` |
| aspects | array<struct<term, score>> | noun phrases and the sentiment of their sentences |
| keywords | array<string> | lemmas of content words (no stop words) |
| topics | array<string> | pricing, product, market, people, partnership, legal, finance |
| price, old_price | double | parsed prices |
| platform, format, country | string | kept from the raw record |
| engagement | long | parsed engagement |

## 3. Results tables (HDFS Parquet/JSON + MongoDB `results`)

| Table | One row = | Main columns |
|---|---|---|
| kpis | the run | documents, sources, news/pages/products, mentions, duplicates_removed, avg_sentiment, date range |
| share_of_voice | an entity | mentions, share, positive/neutral/negative, net_sentiment |
| sentiment_timeline | entity × week | mentions, avg_sentiment, rolling_sentiment (4 weeks) |
| trends | an entity | weeks, slope (least squares), last_count, zscore, spike |
| rising_keywords | a keyword | count (last 30 days), prev_count, growth |
| distinctive_keywords | entity × keyword | tf, TF-IDF score, rank |
| aspect_matrix | entity × aspect | docs, avg_sentiment |
| topics | entity × topic (the project's own topics when it has some, see focus.py) | docs, avg_sentiment |
| topics_base | entity × base topic (the 7 fixed ones, used by the SWOT rules) | docs, avg_sentiment |
| prices | a product | entity, product_name, price, old_price, discount_pct |
| price_index | an entity | products, median_price, index_vs_company |
| price_matches | a pair of similar products | prices and gap % |
| sources | a domain/publisher | docs, avg_sentiment |
| evidence | a document | the most polarised documents per entity (links for SWOT/alerts) |
| swot | a SWOT point | quadrant S/W/O/T, title, detail, metric, evidence links |
| alerts | an alert | severity, rule, entity, message, evidence |
| source_mix | source_type × platform × format | docs, avg_sentiment, engagement |
| social | platform × entity | posts, engagement, avg_sentiment, positive, negative |
| countries | a publisher country | docs, avg_sentiment, top_entity |
| metric_series | source × entity × metric × day | value, unit |
| metric_summary | source × entity × metric | avg_30d, avg_prev_30d, change_pct, slope_per_day, forecast_30d (regr_slope / regr_intercept) |
| financials | entity × metric × period | value, unit, yoy_pct (LAG window) |

## 4. MongoDB collections

| Collection | Content |
|---|---|
| users | email (unique), name, password_hash |
| projects | form fields, urls (with owner and badges), status, progress (pct, stage, log), runs history, last_run_id |
| jobs | the queue: project_id, run_id, status queued/running/done/failed |
| documents | clean texts of the latest run, text index on title + text with per-document language |
| results | {project_id, run_id, table, rows} |
| site_memory | one per site (_id = domain): fingerprint of the content block (main) and of the product card (card), see adaptive.py |
