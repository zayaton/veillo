"""Veillo's SOURCE CONNECTORS: one small module per kind of source (the "Variety" of Big Data).

The expert's websites are crawled by pipeline/acquisition (HTML). Everything else lives here:

    category    connector           format   what it brings                                key needed?
    ---------   -----------------   ------   -------------------------------------------   -----------
    news        google_news         XML      news articles (RSS search)                    no
    news        site_rss            XML      the competitors' own RSS / Atom feeds         no
    news        gdelt               JSON     world news with the publisher's COUNTRY       no
    documents   pdf                 PDF      reports, brochures, price lists on the sites  no
    documents   uploads             mixed    files the expert uploads (PDF, DOCX, CSV...)  no
    social      youtube             XML/JSON channel videos (RSS) + search & comments (API) expert's key optional
    social      reddit              JSON     posts mentioning the entities                 expert's free app keys
    social      mastodon            JSON     posts with the entities' hashtags             no
    social      bluesky             JSON     posts mentioning the entities                 expert's app password
    social      x                   JSON     recent posts mentioning the entities          expert's paid token
    social      facebook            JSON     posts of the brands' pages (Graph API)        expert's token
    social      instagram           JSON     brands' posts + followers (Business Discovery) expert's token
    social      tiktok              JSON     videos mentioning the entities (Research API)  expert's research keys
    social      linkedin            JSON     company pages' posts + followers              expert's token
    social      telegram            HTML     posts of public channels                      no
    social      hackernews          JSON     tech discussions (stories + comments)         no
    social      lemmy               JSON     forum posts (Reddit-like fediverse)           no
    data        wikipedia_views     JSON     daily public interest per entity (time series) no
    data        sec_edgar           JSON     official filings + revenue of listed rivals   no

Every connector has the same shape:   collect(project, ctx) -> {"docs": [...], "metrics": [...]}
    docs     texts (one raw record each, same fields for every source: storage/schemas.RAW_FIELDS)
    metrics  numbers over time (storage/schemas.METRIC_FIELDS), e.g. 2 400 Wikipedia views on 3 Dec
The keys are the EXPERT's own (page "Connected accounts", stored encrypted: storage/credentials.py);
pipeline/sources/keys.py describes each network. The orchestrator (pipeline/run.py) passes them in
ctx["keys"] and calls the connectors the expert switched on; one failing
connector never stops the run. Spark job 1 then turns every format into the SAME clean table.
"""
import re
from dataclasses import dataclass, field


@dataclass
class Source:
    id: str
    label: str
    category: str               # news | documents | social | data
    fmt: str                    # the raw format, shown as a badge
    about: str                  # one line for the expert
    platform: str = None        # needs the expert's key for this network (pipeline/sources/keys.py)
    optional_keys: bool = False                     # True = works without the key, better with it
    default: str = "on"                             # on | off | tech (on for tech/digital markets only)

    def configured(self, creds=None):
        """creds = the expert's saved keys {platform: fields} (the .env keys count too)."""
        if not self.platform:
            return True
        from pipeline.sources import keys
        return keys.connected(creds or {}, self.platform)

    def available(self, creds=None):
        return self.optional_keys or self.configured(creds)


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
           "New videos on the brands' channels, and with your key, every video about them and their comments.",
           platform="youtube", optional_keys=True),
    Source("reddit", "Reddit", "social", "API · JSON",
           "Posts that mention your company and competitors.", platform="reddit"),
    Source("mastodon", "Mastodon", "social", "API · JSON",
           "Public posts that use the brands' hashtags."),
    Source("bluesky", "Bluesky", "social", "API · JSON",
           "Posts that mention your company and competitors.", platform="bluesky"),
    Source("x", "X (Twitter)", "social", "API · JSON",
           "Recent posts that mention the brands, with likes and reposts.", platform="x"),
    Source("facebook", "Facebook", "social", "Graph API · JSON",
           "Posts of the brands' Facebook pages, with reactions and comments.", platform="facebook"),
    Source("instagram", "Instagram", "social", "Graph API · JSON",
           "The brands' posts, likes and followers.", platform="instagram"),
    Source("tiktok", "TikTok", "social", "API · JSON",
           "Videos that mention the brands, with views and likes.", platform="tiktok"),
    Source("linkedin", "LinkedIn", "social", "API · JSON",
           "Posts of the brands' company pages and their followers.", platform="linkedin"),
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

TECH_WORDS = ("tech", "software", "saas", "cloud", "ai", "app", "digital", "telecom", "cyber",
              "data", "internet", "web", "mobile", "gaming", "fintech", "electronics", "semiconductor")


def is_tech(project):
    text = " ".join([project.get("domain") or "", project.get("goal") or ""] + list(project.get("keywords") or []))
    return bool(set(re.findall(r"[a-z0-9]+", text.lower())) & set(TECH_WORDS))


def default_selection(project, creds=None):
    """What is switched on for a new project (the expert can change it on the Sources page)."""
    tech = is_tech(project)
    return {s.id: s.available(creds) and (s.default == "on" or (s.default == "tech" and tech)) for s in CATALOGUE}


def selection(project, creds=None):
    """The connectors the expert switched on (older projects: the defaults).
    creds = the project owner's saved keys: a network without a key stays off."""
    chosen = project.get("sources")
    base = default_selection(project, creds)
    if isinstance(chosen, dict):
        base.update({k: bool(v) for k, v in chosen.items() if k in BY_ID})
    return {k: v and BY_ID[k].available(creds) for k, v in base.items()}


def status(s, creds=None):
    """Badge for the Sources page."""
    if s.configured(creds):
        return "ready", "Ready" if not s.platform else "Connected"
    if s.optional_keys:
        return "partial", "Ready · more with your key"
    return "missing", "Connect your account to use it"
