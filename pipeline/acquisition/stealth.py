"""Protected websites (Cloudflare "Just a moment...", other anti-bot checks), read with Scrapling.

Scrapling (https://github.com/D4Vinci/Scrapling, BSD-3) is used AS A LIBRARY here. When a site answers
our normal request with an anti-bot check (403 / 503 + challenge page), we escalate step by step,
from the cheapest method to the most expensive one:

  1. IMPERSONATION (scrapling Fetcher, curl_cffi). A plain Python request is recognised by its TLS
     handshake and HTTP/2 settings, which differ from a browser's. curl_cffi reproduces those of a
     real Chrome, with matching browser headers. Fast (like a normal request), passes light checks.
  2. STEALTH BROWSER (scrapling StealthySession, Patchright = patched Chromium). A real browser whose
     automation traces are hidden (navigator.webdriver, headless markers, canvas / WebRTC leaks), with
     solve_cloudflare=True: it waits for Cloudflare's check (and clicks the Turnstile box when one is
     shown) and keeps the clearance cookie. ONE session is opened per site and reused for all its
     pages, so the check is solved once, not on every page. Slow (5-15 s a page): STEALTH_MAX_PAGES.
  3. PROXY ROTATION (scrapling ProxyRotator), optional: with SCRAPLING_PROXIES in .env, every request of
     steps 1-2 goes out through the next proxy of the list (cyclic rotation). Empty = no proxy.

Our robots.txt check, the delay between two requests to one site and the page limit still apply to
every method. Switch the whole thing off with SCRAPLING_STEALTH=off.

spider_crawl() is the other crawler (CRAWLER=scrapling in .env): Scrapling's Spider framework
(async scheduler with priorities, per-domain concurrency, AutoThrottle, robots.txt) instead of our BFS.
"""
import logging
import time

from requests.structures import CaseInsensitiveDict

from pipeline import config
from pipeline.acquisition import politeness

log = logging.getLogger(__name__)
logging.getLogger("scrapling").setLevel(logging.WARNING)      # one line per page otherwise


def available():
    try:
        import scrapling.fetchers  # noqa: F401
        return True
    except ImportError:
        return False


def _rotator():
    if not config.SCRAPLING_PROXIES:
        return None
    from scrapling.engines.toolbelt import ProxyRotator
    return ProxyRotator(config.SCRAPLING_PROXIES)


_ROTATOR = None


def rotator():
    """One shared ProxyRotator (cyclic) for the whole worker, or None without proxies."""
    global _ROTATOR
    if _ROTATOR is None and config.SCRAPLING_PROXIES:
        _ROTATOR = _rotator()
    return _ROTATOR


class Page:
    """A Scrapling response shaped like a requests.Response (what the rest of the crawler reads)."""
    def __init__(self, r, method):
        self.url = str(r.url)
        self.status_code = int(r.status)
        body = r.body
        self.content = body if isinstance(body, bytes) else str(body).encode("utf-8", "ignore")
        self.text = str(r.html_content) if method == "stealth" else self.content.decode(r.encoding or "utf-8",
                                                                                         "ignore")
        self.headers = CaseInsensitiveDict(dict(r.headers or {}))
        if method == "stealth" and "content-type" not in self.headers:
            self.headers["Content-Type"] = "text/html"
        self.method = method


def passed(resp):
    """True if a real page came back (not an error, not a challenge page)."""
    if resp is None or resp.status_code != 200:
        return False
    head = (resp.text or "")[:4000].lower()
    return not ("just a moment" in head or "cf-turnstile" in head or "challenge-platform" in head
                or "attention required" in head)


# ------------------------------------------------------------------------------- 1. impersonation
def impersonate_get(url, check_robots=True):
    """GET with a real Chrome's TLS / HTTP2 fingerprint and headers (Scrapling Fetcher). Page or None."""
    if not available() or (check_robots and not politeness.allowed(url)):
        return None
    from scrapling.fetchers import Fetcher
    politeness.wait_turn(url)
    t0 = time.time()
    try:
        r = Fetcher.get(url, impersonate="chrome", stealthy_headers=True, timeout=config.REQUEST_TIMEOUT + 8,
                        retries=1, follow_redirects=True, proxy_rotator=rotator())
        page = Page(r, "impersonate")
    except Exception as e:
        log.info("impersonation failed for %s: %s", url, e)
        page = None
    politeness.feedback(url, page, time.time() - t0)
    return page


# ------------------------------------------------------------------------------- 2. stealth browser
class StealthSite:
    """One stealth browser session for one site. Use it from ONE thread only (Playwright rule)."""
    def __init__(self):
        self._cm = None
        self._session = None
        self.failed = False

    def _open(self):
        from scrapling.fetchers import StealthySession
        kw = dict(headless=True, solve_cloudflare=True, network_idle=True, block_ads=True,
                  block_webrtc=True, hide_canvas=True, locale="fr-FR", timeout=config.STEALTH_TIMEOUT * 1000,
                  retries=2, extra_flags=["--no-sandbox", "--disable-dev-shm-usage"])
        if rotator() is not None:
            kw["proxy_rotator"] = rotator()
        self._cm = StealthySession(**kw)
        self._session = self._cm.__enter__()

    def fetch(self, url, check_robots=True):
        if self.failed or not available() or (check_robots and not politeness.allowed(url)):
            return None
        politeness.wait_turn(url)
        t0 = time.time()
        try:
            if self._session is None:
                self._open()
            page = Page(self._session.fetch(url), "stealth")
        except Exception as e:
            log.info("stealth browser failed for %s: %s", url, e)
            page = None
            if self._session is None:      # the browser itself cannot start: do not retry on every page
                self.failed = True
        politeness.feedback(url, page, time.time() - t0)
        return page

    def close(self):
        if self._cm is not None:
            try:
                self._cm.__exit__(None, None, None)
            except Exception:
                pass
        self._cm = self._session = None


def unlock(url):
    """Tries the methods in order on a page that answered with an anti-bot check.
    Returns (page, method, StealthSite or None). page is None if every method failed."""
    if not config.SCRAPLING_STEALTH or not available():
        return None, None, None
    page = impersonate_get(url)
    if passed(page):
        return page, "impersonate", None
    site = StealthSite()
    page = site.fetch(url)
    if passed(page):
        return page, "stealth", site
    site.close()
    return None, None, None


# ------------------------------------------------------------------------------- Scrapling's Spider
def spider_crawl(seed, keywords, max_pages, max_depth, stealth=False, skip=None):
    """CRAWLER=scrapling: the site is crawled by a Scrapling Spider.
    Returns a list of (url, depth, html). Links containing a project keyword get a higher priority."""
    import anyio
    from scrapling.fetchers import AsyncStealthySession, FetcherSession
    from scrapling.spiders import Spider

    site = politeness.site_key(seed)
    kw = [k.lower() for k in keywords if k]
    pages = []
    seen = {politeness.normalize_url(seed)}
    scheduled = [1]
    rot = rotator()

    class VeilloSpider(Spider):
        name = "veillo"
        start_urls = [seed]
        robots_txt_obey = True
        concurrent_requests = config.PAGES_IN_PARALLEL_PER_SITE
        concurrent_requests_per_domain = config.PAGES_IN_PARALLEL_PER_SITE
        download_delay = config.MIN_DELAY_SECONDS
        autothrottle_enabled = True
        autothrottle_start_delay = config.MIN_DELAY_SECONDS
        logging_level = logging.WARNING

        def configure_sessions(self, manager):
            manager.add("fast", FetcherSession(impersonate="chrome", stealthy_headers=True, proxy_rotator=rot),
                        default=not stealth)
            if config.SCRAPLING_STEALTH:
                skw = dict(headless=True, solve_cloudflare=True, network_idle=True, block_ads=True,
                           timeout=config.STEALTH_TIMEOUT * 1000, extra_flags=["--no-sandbox",
                                                                                "--disable-dev-shm-usage"])
                if rot is not None:
                    skw["proxy_rotator"] = rot
                manager.add("stealth", AsyncStealthySession(**skw), default=stealth, lazy=not stealth)

        async def is_blocked(self, response):
            return False             # parse() decides: a blocked page is retried with the stealth session

        async def parse(self, response):
            depth = response.meta.get("depth", 0)
            html = str(response.html_content)
            blocked = response.status in (401, 403, 429, 503) or "just a moment" in html[:4000].lower()
            if blocked:
                if config.SCRAPLING_STEALTH and not response.meta.get("stealth"):
                    yield response.follow(response.url, sid="stealth", dont_filter=True,
                                          meta={"depth": depth, "stealth": True})
                return
            if response.status != 200 or len(pages) >= max_pages:
                return
            pages.append((str(response.url), depth, html))
            if depth >= max_depth:
                return
            for a in response.css("a[href]"):
                if scheduled[0] >= max_pages * 2:      # enough requests queued for the page limit
                    return
                href = a.attrib.get("href")
                nxt = politeness.normalize_url(href or "", base=str(response.url))
                if not nxt or politeness.site_key(nxt) != site or (skip and skip(nxt)):
                    continue
                anchor = str(a.text or "").lower()
                if nxt in seen:
                    continue
                seen.add(nxt)
                scheduled[0] += 1
                hot = any(k in (nxt + " " + anchor).lower() for k in kw)
                yield response.follow(nxt, priority=1 if hot else 0,
                                      meta={"depth": depth + 1, "stealth": response.meta.get("stealth", False)})

    async def run():
        spider = VeilloSpider()
        async for _ in spider.stream():
            pass
        # parse() yields no items: pages are collected in the closure; stop when enough are kept
    try:
        anyio.run(run)
    except Exception as e:
        log.info("Scrapling spider failed for %s: %s", seed, e)
    return pages[:max_pages]
