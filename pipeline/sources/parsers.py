"""One PARSER per file format: bytes in, text records (and sometimes numbers) out.

    PDF   pdfplumber: text of every page + the tables it detects (pdfminer layout analysis)
    DOCX  python-docx: paragraphs + tables of a Word document
    TXT / MD / HTML   plain text (HTML: boilerplate removed like a web page)
    CSV / XLSX / JSON TABULAR data: if a column holds long texts (e.g. customer reviews), every row
          becomes a document; if the columns are a date + numbers (e.g. monthly sales), they become
          metrics (time series), comparable with the market data
    XML   RSS/Atom feed -> one record per item; any other XML -> one record per repeated element
"""
import io
import json
import re

from pipeline.acquisition.scraper import iso_date
from pipeline.sources.common import strip_html

MAX_PAGES = 60
MAX_ROWS = 5000
WS = re.compile(r"\s+")
TEXT_EXT = {"txt", "md", "text"}
TABLE_EXT = {"csv", "tsv", "xlsx", "xls", "json", "jsonl"}
SUPPORTED = {"pdf", "docx", "html", "htm", "xml", "rss"} | TEXT_EXT | TABLE_EXT


def ext_of(name):
    return (name.rsplit(".", 1)[-1] if "." in name else "").lower()


def _pdf_date(v):
    """PDF metadata date 'D:20240315120000+01'00'' -> ISO"""
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", str(v or ""))
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}T00:00:00" if m else None


def parse_pdf(data):
    import pdfplumber
    parts, n_tables = [], 0
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        meta = pdf.metadata or {}
        n_pages = len(pdf.pages)
        for page in pdf.pages[:MAX_PAGES]:
            parts.append(page.extract_text() or "")
            try:
                for t in page.extract_tables():
                    n_tables += 1
                    rows = [" | ".join(c or "" for c in row) for row in t if row and any(row)]
                    parts.append("\n".join(rows))
            except Exception:
                pass
    text = WS.sub(" ", "\n".join(parts)).strip()
    return {"title": (meta.get("Title") or "").strip() or None, "text": text, "author": meta.get("Author"),
            "published_at": _pdf_date(meta.get("CreationDate")), "pages": n_pages, "tables": n_tables}


def parse_docx(data):
    import docx
    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    props = d.core_properties
    return {"title": props.title or None, "text": "\n".join(parts), "author": props.author or None,
            "published_at": props.created.isoformat() if props.created else None, "tables": len(d.tables)}


def _frame(data, ext):
    import pandas as pd
    if ext in ("csv", "tsv"):
        raw = data.decode("utf-8", errors="replace")
        sep = "\t" if ext == "tsv" else (";" if raw[:2000].count(";") > raw[:2000].count(",") else ",")
        return pd.read_csv(io.StringIO(raw), sep=sep, nrows=MAX_ROWS)
    if ext in ("xlsx", "xls"):
        return pd.read_excel(io.BytesIO(data), nrows=MAX_ROWS)
    rows = [json.loads(l) for l in data.decode("utf-8").splitlines() if l.strip()] if ext == "jsonl" else json.loads(data)
    if isinstance(rows, dict):     # {"items": [...]} or {"data": [...]}
        rows = next((v for v in rows.values() if isinstance(v, list)), [rows])
    return pd.json_normalize(rows[:MAX_ROWS])


def _pick(cols, words):
    return next((c for c in cols if any(w in str(c).lower() for w in words)), None)


def parse_table(data, ext, default_entity):
    """Returns (docs, metrics, info)."""
    import pandas as pd
    df = _frame(data, ext)
    df.columns = [str(c) for c in df.columns]
    obj = [c for c in df.columns if df[c].dtype == object]
    lengths = {c: df[c].dropna().astype(str).str.len().mean() for c in obj}
    text_col = max((c for c in obj if lengths.get(c, 0) >= 30), key=lambda c: lengths[c], default=None)
    date_col = _pick(df.columns, ("date", "time", "created", "published", "day", "month", "period", "jour"))
    if date_col is None:
        for c in obj:
            if pd.to_datetime(df[c].head(30), errors="coerce").notna().mean() > 0.8:
                date_col = c
                break
    title_col = _pick([c for c in obj if c != text_col], ("title", "subject", "headline", "titre", "sujet"))
    ent_col = _pick([c for c in obj if c not in (text_col, title_col, date_col)],
                    ("brand", "company", "competitor", "entity", "marque", "entreprise", "concurrent"))
    rating_col = _pick([c for c in df.columns if df[c].dtype != object], ("rating", "stars", "score", "note", "likes"))
    docs, metrics = [], []
    if text_col:
        for _, r in df.iterrows():
            text = str(r[text_col]) if pd.notna(r[text_col]) else ""
            if len(text) < 10:
                continue
            docs.append({"title": (str(r[title_col]) if title_col and pd.notna(r[title_col]) else text[:120]),
                         "text": text, "published_at": iso_date(r[date_col]) if date_col and pd.notna(r[date_col]) else None,
                         "owner": str(r[ent_col]) if ent_col and pd.notna(r[ent_col]) else None,
                         "engagement": str(int(r[rating_col])) if rating_col and pd.notna(r[rating_col]) else None})
        info = f"{len(docs)} rows of text (column “{text_col}”)"
    elif date_col:
        nums = [c for c in df.columns if c not in (date_col, ent_col) and pd.api.types.is_numeric_dtype(df[c])]
        for _, r in df.iterrows():
            d = iso_date(r[date_col]) if pd.notna(r[date_col]) else None
            if not d:
                continue
            for c in nums[:8]:
                if pd.notna(r[c]):
                    metrics.append({"entity": str(r[ent_col]) if ent_col and pd.notna(r[ent_col]) else default_entity,
                                    "metric": c, "date": d[:10], "value": str(float(r[c]))})
        info = (f"{len(metrics)} values in {len(nums[:8])} numeric columns over time" if metrics
                else "a date column but no numbers or text: nothing usable")
    else:
        info = "no text column and no date column: nothing usable"
    return docs, metrics, info


def parse_xml(data):
    """RSS / Atom -> items; other XML -> one record per repeated element (e.g. <product>, <review>)."""
    head = data[:3000].decode("utf-8", errors="ignore").lower()
    if "<rss" in head or "<feed" in head or "<rdf" in head:
        import feedparser
        f = feedparser.parse(data)
        return [{"title": strip_html(e.get("title")), "text": strip_html(e.get("summary") or e.get("description") or e.get("title")),
                 "published_at": iso_date(e.get("published") or e.get("updated")), "url": e.get("link")}
                for e in f.entries]
    from lxml import etree
    root = etree.fromstring(data, parser=etree.XMLParser(recover=True, huge_tree=True))
    if root is None:
        return []
    counts = {}
    for el in root.iter():
        if isinstance(el.tag, str):
            counts[el.tag] = counts.get(el.tag, 0) + 1
    repeated = [t for t, n in counts.items() if n >= 2 and t != root.tag]
    best = max(repeated, key=lambda t: sum(len(" ".join(e.itertext())) for e in root.iter(t)), default=None)
    items = list(root.iter(best)) if best else [root]
    out = []
    for e in items[:MAX_ROWS]:
        text = WS.sub(" ", " ".join(e.itertext())).strip()
        if len(text) >= 20:
            title = next((c.text for c in e if isinstance(c.tag, str) and re.search(r"title|name|nom", c.tag, re.I) and c.text), None)
            date = next((c.text for c in e if isinstance(c.tag, str) and re.search(r"date|time", c.tag, re.I) and c.text), None)
            out.append({"title": (title or text[:120]).strip(), "text": text, "published_at": iso_date(date)})
    return out


def parse_file(name, data, default_entity=None):
    """Any supported file -> (list of text records, list of metric rows, one-line summary)."""
    ext = ext_of(name)
    if ext == "pdf":
        p = parse_pdf(data)
        return [p], [], f"{p['pages']} pages, {p['tables']} tables"
    if ext == "docx":
        p = parse_docx(data)
        return [p], [], f"Word document, {p['tables']} tables"
    if ext in ("html", "htm"):
        from pipeline.acquisition.scraper import scrape
        p = scrape(data.decode("utf-8", errors="replace"), "")
        return [p], [], "HTML page"
    if ext in TEXT_EXT:
        text = data.decode("utf-8", errors="replace")
        return [{"title": text.strip().split("\n", 1)[0][:120], "text": text}], [], "text file"
    if ext in ("xml", "rss"):
        items = parse_xml(data)
        return items, [], f"{len(items)} XML records"
    if ext in TABLE_EXT:
        return parse_table(data, ext, default_entity)
    raise ValueError(f"unsupported file type .{ext}")
