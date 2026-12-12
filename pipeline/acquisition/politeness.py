"""Politeness rules used by every module that downloads something.

- robots.txt is read once per site and cached (urllib.robotparser)
- a minimum delay between two requests to the same domain (max of our delay and Crawl-delay)
- an honest User-Agent
- automatic retries with exponential backoff on 429 / 5xx (1 s, 2 s, 4 s)
- AUTOTHROTTLE (as in Scrapy / Scrapling): the delay of each site follows its response time.
      new delay = (old delay + latency / TARGET_PARALLEL) / 2      never below the minimum above
  A slow server (= busy) gets fewer requests; a fast one gets them a little faster, down to the minimum.
  A 429 "too many requests" or a 503 doubles the delay (or waits what Retry-After asks), up to 30 s.
"""
import threading
import time
import urllib.robotparser
from urllib.parse import urlparse, urlunparse, urljoin, parse_qsl, urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from pipeline import config

_local = threading.local()
_robots = {}
_robots_lock = threading.Lock()
_last_hit = {}
_hit_lock = threading.Lock()
_throttle = {}                 # domain -> current delay chosen by the autothrottle
TARGET_PARALLEL = 2.0
MAX_THROTTLE = 30.0

TRACKING_PARAMS = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "xtor", "variant")  # variant: same product page


def session():
    """One requests.Session per thread (connection re-use + retries)."""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers.update(config.BROWSER_HEADERS)
        retry = Retry(total=3, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=("GET", "HEAD"), respect_retry_after_header=True)
        adapter = HTTPAdapter(max_retries=retry, pool_maxsize=10)
        s.mount("http://", adapter)
        s.mount("https://", adapter)
        _local.session = s
    return s


def normalize_url(url, base=None):
    """Canonical form of a URL so that the same page is never visited twice:
    lowercase scheme/host, no #fragment, no tracking parameters, no trailing slash."""
    if base:
        url = urljoin(base, url)
    p = urlparse(url.strip())
    if p.scheme not in ("http", "https"):
        return None
    host = p.netloc.lower()
    if host.endswith(":80") or host.endswith(":443"):
        host = host.rsplit(":", 1)[0]
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False)
             if not k.lower().startswith(TRACKING_PARAMS)]
    path = p.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urlunparse((p.scheme.lower(), host, path, "", urlencode(query), ""))


def domain_of(url):
    host = urlparse(url).netloc.lower()
    return host


def site_key(url):
    """www.example.com and example.com are the same site."""
    h = domain_of(url)
    return h[4:] if h.startswith("www.") else h


def robots_for(url):
    p = urlparse(url)
    key = f"{p.scheme}://{p.netloc}"
    with _robots_lock:
        if key in _robots:
            return _robots[key]
    rp = urllib.robotparser.RobotFileParser()
    rp.set_url(key + "/robots.txt")
    try:
        r = session().get(key + "/robots.txt", timeout=config.REQUEST_TIMEOUT)
        if r.status_code in (401, 403):
            rp.disallow_all = True
        elif r.status_code >= 400:
            rp.allow_all = True
        else:
            rp.parse(r.text.splitlines())
    except requests.RequestException:
        rp.allow_all = True       # no robots.txt reachable = no restriction declared
    with _robots_lock:
        _robots[key] = rp
    return rp


def allowed(url):
    try:
        return robots_for(url).can_fetch(config.USER_AGENT, url)
    except Exception:
        return True


def crawl_delay(url):
    try:
        d = robots_for(url).crawl_delay(config.USER_AGENT)
    except Exception:
        d = None
    return min(max(float(d or 0), config.MIN_DELAY_SECONDS), config.MAX_CRAWL_DELAY)


def current_delay(url):
    """Delay before the next request to this site: robots.txt / our minimum, raised by the autothrottle."""
    return max(crawl_delay(url), _throttle.get(domain_of(url), 0.0))


def feedback(url, response, latency):
    """Autothrottle: adapts the delay of a site after each response."""
    dom = domain_of(url)
    base = crawl_delay(url)
    with _hit_lock:
        old = _throttle.get(dom, base)
        if response is not None and response.status_code in (429, 503):
            try:
                wait = float(response.headers.get("Retry-After", ""))
            except ValueError:
                wait = 0.0
            new = max(old * 2, wait, base)
        elif response is None:            # timeout / connection error: slow down a little
            new = old * 1.5
        else:
            new = (old + latency / TARGET_PARALLEL) / 2
        _throttle[dom] = min(max(new, base), MAX_THROTTLE)


def wait_turn(url):
    """Sleeps if the last request to this domain was too recent."""
    dom = domain_of(url)
    delay = current_delay(url)
    with _hit_lock:
        last = _last_hit.get(dom, 0)
        wait = last + delay - time.time()
        _last_hit[dom] = max(time.time(), last + delay)
    if wait > 0:
        time.sleep(wait)


def polite_get(url, check_robots=True, timeout=None, **kw):
    """GET that respects robots.txt and the delay. Returns a Response or None."""
    if check_robots and not allowed(url):
        return None
    wait_turn(url)
    t0 = time.time()
    try:
        r = session().get(url, timeout=timeout or config.REQUEST_TIMEOUT, **kw)
    except requests.RequestException:
        r = None
    feedback(url, r, time.time() - t0)
    return r


def is_html(response):
    return response is not None and "html" in response.headers.get("Content-Type", "").lower()
