"""Veillo's SOURCE CONNECTORS: one small module per kind of source (the "Variety" of Big Data).

The expert's websites are crawled by pipeline/acquisition (HTML). Everything else lives here:

    category    connector           format   what it brings                                key needed?
    ---------   -----------------   ------   -------------------------------------------   -----------
    news        google_news         XML      news articles (RSS search)                    no
    news        site_rss            XML      the competitors' own RSS / Atom feeds         no
    news        gdelt               JSON     world news with the publisher's COUNTRY       no
    documents   pdf                 PDF      reports, brochures, price lists on the sites  no
    documents   uploads             mixed    files the expert uploads (PDF, DOCX, CSV...)  no
    social      youtube             XML/JSON channel videos (RSS) + search & comments (API) API key optional
    social      reddit              JSON     posts mentioning the entities                 free app keys
    social      mastodon            JSON     posts with the entities' hashtags             no
    social      bluesky             JSON     posts mentioning the entities                 free app password
    social      telegram            HTML     posts of public channels                      no
    social      hackernews          JSON     tech discussions (stories + comments)         no
    social      lemmy               JSON     forum posts (Reddit-like fediverse)           no
    data        wikipedia_views     JSON     daily public interest per entity (time series) no
    data        sec_edgar           JSON     official filings + revenue of listed rivals   no

Every connector has the same shape:   collect(project, ctx) -> {"docs": [...], "metrics": [...]}
    docs     texts (one raw record each, same fields for every source: storage/schemas.RAW_FIELDS)
    metrics  numbers over time (storage/schemas.METRIC_FIELDS), e.g. 2 400 Wikipedia views on 3 Dec
The orchestrator (pipeline/run.py) calls the connectors the expert switched on; one failing
connector never stops the run. Spark job 1 then turns every format into the SAME clean table.
"""
import os
import re
from dataclasses import dataclass, field


@dataclass
class Source:
    id: str
    label: str
    category: str               # news | documents | social | data
    fmt: str                    # the raw format, shown as a badge
    about: str                  # one line for the expert
    keys: list = field(default_factory=list)       # env variables needed (empty = works out of the box)
    optional_keys: bool = False                     # True = works without the keys, better with them
    default: str = "on"                             # on | off | tech (on for tech/digital markets only)

    def configured(self):
        return all(os.environ.get(k) for k in self.keys)

    def available(self):
        return self.optional_keys or self.configured()


CATALOGUE = [
    Source("google_news", "Google News", "news", "RSS · XML",
           "News articles found with your keywords and competitor names, per region and language."),
    Source("site_rss", "Press releases", "news", "RSS · Atom",
           "The latest press releases and blog posts published on the websites you follow."),
    Source("gdelt", "World press", "news", "API · JSON",
           "Newspapers from every country (GDELT): shows where in the world people write about you."),
    Source("pdf", "PDF documents", "documents", "PDF",
           "Annual reports, brochures and price lists published on the websites."),
    Source("uploads", "Your own files", "documents", "PDF · DOCX · CSV · XLSX · JSON · XML",
           "Files you upload: customer reviews, market studies, sales figures."),
    Source("youtube", "YouTube", "social", "RSS · API",
           "New videos on the brands' channels, and with an access key, what viewers say in the comments.",
           keys=["YOUTUBE_API_KEY"], optional_keys=True),
    Source("reddit", "Reddit", "social", "API · JSON",
           "Posts that mention your company and competitors.",
           keys=["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"]),
    Source("mastodon", "Mastodon", "social", "API · JSON",
           "Public posts that use the brands' hashtags."),
    Source("bluesky", "Bluesky", "social", "API · JSON",
           "Posts that mention your company and competitors.",
           keys=["BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD"]),
    Source("telegram", "Telegram", "social", "HTML",
           "Posts of public channels: yours, your competitors', industry news."),
    Source("hackernews", "Hacker News", "social", "API · JSON",
           "What the tech community shares and discusses.", default="tech"),
    Source("lemmy", "Lemmy", "social", "API · JSON",
           "Discussions on community forums.", default="tech"),
    Source("wikipedia_views", "Public interest", "data", "API · JSON",
           "How many people look up each brand on Wikipedia every day, and where it's heading."),
    Source("sec_edgar", "Official figures", "data", "API · JSON · XBRL",
           "Revenue and major announcements of competitors listed in the US (SEC filings)."),
]
BY_ID = {s.id: s for s in CATALOGUE}
CATEGORIES = {"news": "The press", "documents": "Documents", "social": "Social media", "data": "Public data"}

# Not offered, and why: shown on the Sources page so the expert knows we did not forget them.
UNAVAILABLE = [
    ("X (Twitter)", "X charges for access to posts."),
    ("Facebook & Instagram", "Meta only opens the pages you manage yourself."),
    ("TikTok", "TikTok only opens its data to universities."),
    ("LinkedIn", "LinkedIn doesn't allow its posts to be read by other tools."),
]

TECH_WORDS = ("tech", "software", "saas", "cloud", "ai", "app", "digital", "telecom", "cyber",
              "data", "internet", "web", "mobile", "gaming", "fintech", "electronics", "semiconductor")


def is_tech(project):
    text = " ".join([project.get("domain") or "", project.get("goal") or ""] + list(project.get("keywords") or []))
    return bool(set(re.findall(r"[a-z0-9]+", text.lower())) & set(TECH_WORDS))


def default_selection(project):
    """What is switched on for a new project (the expert can change it on the Sources page)."""
    tech = is_tech(project)
    return {s.id: s.available() and (s.default == "on" or (s.default == "tech" and tech)) for s in CATALOGUE}


def selection(project):
    """The connectors the expert switched on (older projects: the defaults)."""
    chosen = project.get("sources")
    base = default_selection(project)
    if isinstance(chosen, dict):
        base.update({k: bool(v) for k, v in chosen.items() if k in BY_ID})
    return {k: v and BY_ID[k].available() for k, v in base.items()}


def status(s):
    """Badge for the Sources page."""
    if s.configured() or not s.keys:
        return "ready", "Ready"
    if s.optional_keys:
        return "partial", "Ready · more with a free access key"
    return "missing", "Needs a free access key (see the setup guide)"
