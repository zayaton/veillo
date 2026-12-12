"""Document connectors: PDFs linked from the websites, and the files the expert uploaded.

PDF: the crawler does not follow links to .pdf files (they are not HTML pages) but it REMEMBERS
them. Here we download the most relevant ones (link text or file name containing a project keyword
first: "annual report", "tarifs", "price list"...), at most 4 per site and 12 per run, 15 MB max.
The original binary file is also kept in the HDFS raw zone (raw/<run_id>/files/), because HDFS
stores ANY format, not only text: we can re-parse it later with a better parser.

UPLOADS: the files sent on the Sources page are stored in HDFS (uploads/) when they are sent;
every run reads them from HDFS and parses them (parsers.py). The incremental step of Spark job 1
skips texts already in the lake, so a file is analysed once even if it stays in the list.
"""
import hashlib
from urllib.parse import unquote, urlparse

from pipeline.acquisition import politeness
from pipeline.sources import parsers
from pipeline.sources.common import doc, metric

MAX_PDF_BYTES = 15_000_000
PER_SITE, PER_RUN = 4, 12


def _name(url):
    return unquote(urlparse(url).path.rsplit("/", 1)[-1]) or url


def pdfs(project, ctx):
    links = ctx.get("pdf_links") or []
    links.sort(key=lambda l: (not l["relevant"], l["depth"]))
    per_site, out = {}, []
    for l in links:
        if len(out) >= PER_RUN:
            break
        site = politeness.site_key(l["url"])
        if per_site.get(site, 0) >= PER_SITE:
            continue
        r = politeness.polite_get(l["url"], timeout=40, stream=True)
        if r is None or r.status_code != 200:
            continue
        if int(r.headers.get("Content-Length") or 0) > MAX_PDF_BYTES:
            continue
        data = r.raw.read(MAX_PDF_BYTES + 1, decode_content=True)
        if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF"):
            continue
        per_site[site] = per_site.get(site, 0) + 1
        try:
            p = parsers.parse_pdf(data)
        except Exception as e:
            ctx["log"](f"PDF: could not read {_name(l['url'])} ({e.__class__.__name__})")
            continue
        path = ctx["save_file"](hashlib.sha1(l["url"].encode()).hexdigest()[:16] + ".pdf", data)
        title = p["title"] if p["title"] and len(p["title"]) > 4 else (l["anchor"] or _name(l["url"]))
        out.append(doc("pdf", "website", "pdf", url=l["url"], title=title[:300], text=p["text"],
                       author=p["author"], published_at=p["published_at"], owner=l.get("owner"),
                       domain=politeness.domain_of(l["url"]), news_source=politeness.domain_of(l["url"])))
        ctx["log"](f"PDF: {title[:60]} · {p['pages']} pages, {p['tables']} tables")
    if not links:
        ctx["log"]("PDF: no PDF link found on the crawled pages")
    return {"docs": out, "metrics": []}


def uploads(project, ctx):
    from storage import hdfs
    company = (project.get("company") or {}).get("name")
    docs, metrics = [], []
    for f in project.get("uploads") or []:
        try:
            data = hdfs.read_file(f["hdfs_path"])
            recs, nums, info = parsers.parse_file(f["name"], data, default_entity=f.get("owner") or company)
        except Exception as e:
            ctx["log"](f"Upload {f['name']}: could not be read ({e})")
            continue
        fmt = parsers.ext_of(f["name"])
        for i, r in enumerate(recs):
            if not (r.get("text") or "").strip():
                continue
            docs.append(doc("upload", "file", fmt, url=r.get("url") or f"upload://{f['name']}#{i + 1}",
                            title=(r.get("title") or f["name"])[:300], text=r["text"], author=r.get("author"),
                            published_at=r.get("published_at"), owner=r.get("owner") or f.get("owner"),
                            news_source=f["name"], domain="upload", engagement=r.get("engagement")))
        for m in nums:
            metrics.append(metric("upload", m["entity"], m["metric"], m["date"], m["value"], "", f["name"]))
        ctx["log"](f"Upload {f['name']}: {info}")
    return {"docs": docs, "metrics": metrics}
