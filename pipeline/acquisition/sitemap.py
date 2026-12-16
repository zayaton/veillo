"""sitemap.xml: the list of pages a site WANTS search engines to know (XML, sitemaps.org protocol).

    <urlset>   <url><loc>https://site/page</loc><lastmod>2026-12-01</lastmod></url> ... </urlset>
    <sitemapindex> <sitemap><loc>https://site/sitemap-posts.xml</loc></sitemap> ... </sitemapindex>

Where to find it: the "Sitemap:" lines of robots.txt, else /sitemap.xml. A big site splits it into
several files listed by a sitemap INDEX; we open at most 3 of them (those whose name looks useful).

Why: link-following (BFS) only finds pages reachable in 2 clicks. The sitemap gives deep pages
directly, with their last modification date, so the crawler can start with RECENT pages and
pages whose address contains a project keyword.
"""
import gzip

from lxml import etree

from pipeline.acquisition import politeness

MAX_CHILD_SITEMAPS = 3
USEFUL = ("news", "post", "blog", "press", "product", "article", "actualit", "presse", "produit")


def _fetch(url, get=None):
    r = get(url) if get else politeness.polite_get(url, timeout=15)
    if r is None or r.status_code != 200:
        return None
    data = r.content
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError:
            return None
    try:
        return etree.fromstring(data, parser=etree.XMLParser(recover=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None


def _locs(root, tag):
    out = []
    for el in root.iter("{*}" + tag):
        loc = el.find("{*}loc")
        mod = el.find("{*}lastmod")
        if loc is not None and loc.text:
            out.append((loc.text.strip(), (mod.text or "").strip() if mod is not None else ""))
    return out


def urls(seed, keywords, limit=15, get=None):
    """Up to `limit` page URLs from the site's sitemap: keyword matches first, then the most recent.
    get: another download function for protected sites (stealth.impersonate_get)."""
    try:
        maps = list(politeness.robots_for(seed).site_maps() or [])
    except Exception:
        maps = []
    if not maps:
        p = politeness.normalize_url(seed)
        maps = [p.split("/", 3)[0] + "//" + p.split("/", 3)[2] + "/sitemap.xml"] if p else []
    pages = []
    for m in maps[:2]:
        root = _fetch(m, get)
        if root is None:
            continue
        if root.tag.endswith("sitemapindex"):
            # useful names first (news, products...), the most recently modified among them
            children = sorted(_locs(root, "sitemap"), key=lambda x: x[1], reverse=True)
            children.sort(key=lambda x: not any(w in x[0].lower() for w in USEFUL))   # stable sort
            for child, _ in children[:MAX_CHILD_SITEMAPS]:
                sub = _fetch(child, get)
                if sub is not None:
                    pages += _locs(sub, "url")
        else:
            pages += _locs(root, "url")
    kw = [k.lower() for k in keywords if k]
    site = politeness.site_key(seed)
    pages = [(u, d) for u, d in pages if politeness.site_key(u) == site]
    pages.sort(key=lambda x: x[1], reverse=True)                       # most recent first
    pages.sort(key=lambda x: not any(k.replace(" ", "-") in x[0].lower() or k in x[0].lower() for k in kw))
    return [u for u, _ in pages[:limit]], len(pages)
