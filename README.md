# Veillo: competitive intelligence platform

INE2 project for **Web Analytics** and **Big Data** (INPT). An expert creates a project (their company, competitors,
keywords, region, languages, time range, alert rules) and chooses the websites to analyse. Veillo then:

1. **collects 15 kinds of sources**: the chosen websites (BFS crawl + sitemap.xml, robots.txt respected), Google News
   and the sites' own RSS feeds, GDELT world news, PDF reports linked from the sites, the expert's own files
   (PDF, DOCX, CSV, XLSX, JSON, XML, TXT), YouTube, Reddit, Mastodon, Bluesky, Telegram, Hacker News, Lemmy,
   Wikipedia pageviews and SEC EDGAR filings (XBRL figures),
2. stores the raw data in an **HDFS** data lake,
3. cleans, deduplicates (MinHash LSH) and enriches every text with **Spark** (language, lemmas, sentiment, entities, aspects, topics),
4. computes the intelligence with **Spark SQL** (share of voice, trends, rising keywords, price index, SWOT, alerts),
5. asks an LLM (**Groq**, free API) which charts best answer the expert's goal: it picks 10 charts of many types
   and explains each one, while every number still comes from Spark,
6. shows everything in a dashboard and exports a **PDF report** and the **data (Excel / CSV)**.

```
 Browser ──► Flask (web) ──► MongoDB (users, projects, job queue, results, full-text documents)
                                   ▲
                    worker ────────┘  claims jobs, runs the pipeline
                      │
     (1) crawl, RSS, APIs, PDFs, files ──► HDFS /raw (JSON Lines + original files)
     (3) Spark job 1      ──► HDFS /clean (Parquet)      Spark standalone cluster
     (4) Spark job 2      ──► HDFS /results + MongoDB    (spark-master + spark-worker)
```

## Run it

Requirements: Docker Desktop (give it at least 8 GB of RAM), internet access.

```bash
git clone https://github.com/zayaton/veillo.git
cd veillo                       # every command runs from this folder (there is no src/ folder)
cp .env.example .env            # then put any long random string in SECRET_KEY
                                # and your own free Groq key in GROQ_API_KEY (console.groq.com)
docker compose up -d --build    # first build: ~10 min (Spark image + spaCy models)
```

The 2 sentiment models are already in `models/`. To train them again (~3 min):
`docker compose exec worker python3 -m training.train_sentiment`.

Without a Groq key everything works except the AI parts: the Insights tab shows a fixed set of charts and the
**Ask Veillo** chat explains how to add the key. After changing `.env`, run `docker compose up -d` again.

Open **http://localhost:5000**, create an account, create a project, pick the URLs, click **Launch analysis**.

| UI | URL |
|---|---|
| Veillo | http://localhost:5000 |
| HDFS NameNode | http://localhost:9870 (Utilities → Browse the file system → /veillo) |
| Spark master | http://localhost:8080 |
| Spark job (while a job runs) | http://localhost:4040 |
| MongoDB (Compass) | mongodb://localhost:27017 |

Useful commands:

```bash
docker compose logs -f worker                       # follow the pipeline
docker compose exec namenode hdfs dfs -ls -R /veillo  # browse the data lake
docker compose exec worker python3 -m pipeline.run --project <id>   # run a project by hand
docker compose exec worker python3 -m pipeline.run --project <id> --run-id <run> --spark-only   # re-run only the 2 Spark jobs
python3 scripts/demo_project.py                     # (inside worker) creates the demo account + project
docker compose down                                 # stop (data is kept in Docker volumes)
docker compose down -v                              # stop AND erase all data
```

## Sources and keys

| Kind | Sources | Formats | Key |
|---|---|---|---|
| Web | your websites (crawl + sitemap.xml) | HTML, JSON-LD, XML | none |
| News | Google News, sites' RSS feeds, **the expert's own news feeds**, GDELT | RSS/Atom XML, JSON | none |
| Documents | PDFs linked from the sites, your uploaded files | PDF, DOCX, CSV, XLSX, JSON, XML, TXT | none |
| Social media | YouTube, Mastodon, Telegram, Hacker News, Lemmy | Atom, JSON, HTML | none (YouTube key adds search + comments) |
| Social media | Reddit, Bluesky, X, Facebook, Instagram, TikTok, LinkedIn | JSON | **the expert's own keys** (page *Connected accounts*) |
| Open data | Wikipedia pageviews, SEC EDGAR | JSON, XBRL | none |

**Websites that a plain download can't read** (`pipeline/acquisition/rendering.py`): product data embedded in the
page as JSON (Next.js, Nuxt…), the public `/products.json` catalogue of Shopify stores, and a headless Chromium
(Playwright) for pages built with JavaScript (at most 5 per site). While the browser renders a page it also records
the JSON answers of the site's own API, and skips images, fonts and ad/tracking scripts.

**Protected websites** (`pipeline/acquisition/stealth.py`), e.g. iam.ma behind Cloudflare's "Just a moment..." check.
When a site answers with an anti-bot check, [Scrapling](https://github.com/D4Vinci/Scrapling) (BSD-3, used as a
library) retries it, from the cheapest method to the most expensive:

| Method | Scrapling tool | What it does |
|---|---|---|
| 1. Impersonation | `Fetcher` (curl_cffi) | the request carries a real Chrome's TLS / HTTP2 fingerprint and headers |
| 2. Stealth browser | `StealthySession` (Patchright) | a browser with its automation traces hidden, that solves the Cloudflare check (`solve_cloudflare`); one session per site, so the check is solved once and its cookie is reused for every page |
| 3. Proxy rotation | `ProxyRotator` | optional: with `SCRAPLING_PROXIES` in `.env`, requests go out through the next proxy of the list |
| Other crawler | `Spider` | optional: `CRAWLER=scrapling` in `.env` crawls the sites with Scrapling's Spider (async scheduler, priorities, AutoThrottle) instead of our BFS |

The method that worked is shown in the run log (Progress page, technical details). robots.txt, the delay between two
requests and the page limit apply to every method. `SCRAPLING_STEALTH=off` in `.env` turns methods 1 and 2 off.

**Ideas taken from Scrapling**, rewritten in our own code:
- `similar.py`: shop listings without structured data. From each price on the page, it climbs to the repeated "card" and
  finds its look-alikes: same depth, same tag, parent and grandparent, similar attributes (Jaccard). Then it reads the
  name, price, old price and link of every card.
- `adaptive.py`: the content block and the product card of each site are fingerprinted (tag, classes, tag path, text
  sample) in Mongo `site_memory`. The next update finds them again by a similarity score, even after a redesign.
- `politeness.py`: AutoThrottle. Each site's delay follows its response time and doubles on 429/503 (or honours
  `Retry-After`). `crawler.py` downloads 2 pages of a site at a time; each page is parsed only once.

**Debugging a website with Scrapling's tools** (inside the worker container):

```bash
docker compose exec worker scrapling shell                     # interactive shell: fetch a page, try CSS selectors
docker compose exec worker scrapling extract fetch "https://www.iam.ma/" /tmp/iam.md --solve-cloudflare
docker compose exec worker cat /tmp/iam.md                     # the page as Markdown: did the check pass?
```

Scrapling also ships an MCP server (`scrapling mcp`, extra `scrapling[ai]`) that lets an AI assistant scrape pages;
Veillo does not need it, so it is not installed.

**The expert's own social media keys** (`webapp/connections.py`, `pipeline/sources/keys.py`, `storage/credentials.py`).
On the *Connected accounts* page the expert pastes, once, the keys of the networks they have access to; every project
then uses them. Each network card explains where to get the key and has a **Test** button (one real API call).
Keys are encrypted with Fernet (AES + HMAC, key derived from `SECRET_KEY`) in Mongo `credentials`, and never shown
again (only their last 4 characters). The `.env` keys still work as a fallback for the demo machine.

| Network | What the expert gives | What we read |
|---|---|---|
| X | Bearer token (Basic plan or above) | recent posts naming the brands (`/2/tweets/search/recent`) |
| Facebook | Graph API access token | posts of the brands' pages (Page Public Content Access) |
| Instagram | access token + their business account ID | the brands' posts and followers (Business Discovery) |
| TikTok | Research API client key + secret | videos naming the brands, last 30 days |
| LinkedIn | access token (Community Management API) | company pages' posts and followers |
| Reddit, Bluesky, YouTube | app keys / app password / API key | as before |

**News feeds of the expert** (`pipeline/acquisition/news_rss.py`). On the *Where to look* page the expert adds the
newspapers they trust: a feed address, or just the website (we find its feed in the page's `<link rel=alternate>` or
at the usual addresses). We also suggest the publishers that wrote most about the market (one Google News search).
At every update, only the articles that name a brand or a keyword are kept.

**Priorities and topics made for the industry** (`pipeline/analysis/focus.py`). On the project form, Groq reads the
industry and the goal and proposes "What matters most to you?" and "Topics you care about", each topic with its words
in English and French. The expert ticks, removes or adds their own. Spark job 2 tags every article of the lake with
these topics (one `RLIKE` per topic on the accent-free text), so a topic added later also covers older articles.
Without Groq, the fixed lists are offered.

## Credits

Fonts: Clash Display and Satoshi (Indian Type Foundry, free licence via Fontshare). Interface motion: [GSAP](https://github.com/greensock/GSAP) (ScrollTrigger, SplitText), [Lenis](https://github.com/darkroomengineering/lenis)
smooth scrolling, and components adapted from [React Bits](https://github.com/DavidHDev/react-bits) (MIT + Commons Clause),
rewritten in plain JavaScript: SplitText, CountUp, SpotlightCard, Magnet, DecryptedText, AnimatedList, ScrollVelocity, Threads.
World map shapes: Natural Earth (public domain), via world-atlas.

## Project structure

```
veillo/
├── docker-compose.yml, Dockerfile, hadoop.env, requirements.txt, .env.example
├── webapp/        Flask website: auth, projects, dashboard, exports, templates, CSS/JS
├── pipeline/      the kitchen
│   ├── run.py         orchestrator of the 5 stages      worker.py  job-queue consumer
│   ├── discovery/     Wikipedia/Wikidata suggestions, URL checker (badges)
│   ├── acquisition/   politeness, BFS crawler, sitemap, scraper, products (JSON-LD), news RSS
│   ├── sources/       one connector per source (GDELT, YouTube, Reddit, Mastodon, PDF, SEC...) + file parsers
│   ├── processing/    Spark job 1 + nlp/ (language, preprocess, sentiment, entities)
│   └── analysis/      Spark job 2 (Spark SQL) + SWOT rules + alert rules + Groq chart planner + assistant (chat)
├── storage/       hdfs.py, mongo.py, schemas.py (the data contract)
├── training/      train_sentiment.py (TF-IDF + logistic regression, VADER baseline)
├── models/        trained models + metrics.json
├── data/samples/  example records in every format
├── scripts/       demo project
└── docs/          architecture and data formats
```

See `docs/architecture.md` and `docs/data_formats.md` for details.
