"""The kitchen's internal settings. The expert never sees these: limits stay internal."""
import os

USER_AGENT = "VeilloBot/1.0 (+educational competitive-intelligence project; respects robots.txt)"
BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
}

# Crawling (BFS)
MAX_DEPTH = 2              # seed page = depth 0
MAX_PAGES_PER_SITE = 40
MAX_SITES_IN_PARALLEL = 6  # different sites in parallel
PAGES_IN_PARALLEL_PER_SITE = 2  # downloads in flight on one site; their STARTS stay spaced by the delay
MIN_DELAY_SECONDS = 1.0    # politeness: minimum delay between 2 requests to the same domain
MAX_CRAWL_DELAY = 5.0      # we accept a robots.txt Crawl-delay up to this value
REQUEST_TIMEOUT = 12
MAX_HTML_BYTES = 3_000_000

# Scrapling (protected sites): see pipeline/acquisition/stealth.py
SCRAPLING_STEALTH = os.environ.get("SCRAPLING_STEALTH", "on").strip().lower() not in ("off", "0", "false", "no")
SCRAPLING_PROXIES = [p.strip() for p in os.environ.get("SCRAPLING_PROXIES", "").split(",") if p.strip()]
CRAWLER = os.environ.get("CRAWLER", "veillo").strip().lower()
STEALTH_MAX_PAGES = 25     # a stealth browser is slow (5-15 s a page): fewer pages for such a site
STEALTH_TIMEOUT = 60       # seconds for one page, Cloudflare check included

# News (RSS)
MAX_NEWS_PER_QUERY = 60

# Cleaning
MIN_TEXT_CHARS = {"page": 200, "product": 10, "news": 25, "pdf": 200, "social": 20, "video": 20,
                  "filing": 60, "upload": 15}
MAX_TEXT_CHARS = 20_000

# Near-duplicate detection (MinHash LSH)
SHINGLE_SIZE = 3           # word 3-grams
JACCARD_DUP_THRESHOLD = 0.8

# Sentiment
NEUTRAL_THRESHOLD = 0.6    # binary model: if max(probability) < 0.6 -> neutral
