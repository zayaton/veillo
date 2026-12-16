"""Social media ACCOUNTS of the entities (a brand's YouTube channel, its Telegram channel...).

They come from three places:
  1. found automatically in the links of the websites the expert checked (most brand sites link
     to their social pages in the footer): url_checker.py calls find_in_links()
  2. found by the crawler on the pages it visits
  3. typed by the expert on the Sources page
YouTube and Telegram accounts are read without a key. Facebook, Instagram and LinkedIn accounts
are read with the expert's own keys (page "Connected accounts"); X and TikTok are searched by name.
"""
import re
from urllib.parse import urlparse

PATTERNS = [
    ("youtube", re.compile(r"^(?:www\.|m\.)?youtube\.com$"), re.compile(r"^/(@[\w.\-]+|channel/UC[\w\-]{22}|c/[\w.\-]+|user/[\w.\-]+)")),
    ("telegram", re.compile(r"^(?:www\.)?(?:t\.me|telegram\.me)$"), re.compile(r"^/(?:s/)?([A-Za-z][\w]{3,})/?$")),
    ("x", re.compile(r"^(?:www\.)?(?:twitter|x)\.com$"), re.compile(r"^/([A-Za-z0-9_]{1,15})/?$")),
    ("instagram", re.compile(r"^(?:www\.)?instagram\.com$"), re.compile(r"^/([\w.]{2,30})/?$")),
    ("facebook", re.compile(r"^(?:www\.|m\.)?facebook\.com$"), re.compile(r"^/([\w.\-]{3,})/?$")),
    ("tiktok", re.compile(r"^(?:www\.)?tiktok\.com$"), re.compile(r"^/(@[\w.]+)/?$")),
    ("linkedin", re.compile(r"^(?:[a-z]{2,3}\.)?linkedin\.com$"), re.compile(r"^/(company/[\w\-%]+)")),
]
IGNORE = {"share", "sharer", "intent", "home", "watch", "embed", "joinchat", "login", "signup", "hashtag",
          "explore", "p", "reel", "results", "feed", "privacy", "legal", "help", "about", "tr", "dialog", "plugins"}
READABLE = {"youtube", "telegram", "facebook", "instagram", "linkedin", "x", "tiktok"}
LABELS = {"youtube": "YouTube", "telegram": "Telegram", "x": "X", "instagram": "Instagram",
          "facebook": "Facebook", "tiktok": "TikTok", "linkedin": "LinkedIn"}


def parse(url):
    """'https://www.youtube.com/@saucony' -> {'platform': 'youtube', 'handle': '@saucony', ...} or None."""
    try:
        p = urlparse(url if "://" in url else "https://" + url)
    except ValueError:
        return None
    host = p.netloc.lower()
    for platform, host_re, path_re in PATTERNS:
        if host_re.match(host):
            m = path_re.match(p.path or "/")
            if not m:
                return None
            handle = m.group(1)
            if handle.lower().strip("@") in IGNORE:
                return None
            return {"platform": platform, "handle": handle,
                    "url": f"https://{host.replace('m.', 'www.', 1) if host.startswith('m.') else host}/{handle}"}
    return None


def find_in_links(hrefs, owner=None):
    """Social accounts among the links of a page (one per platform: the footer link)."""
    found = {}
    for href in hrefs:
        acc = parse(href)
        if acc and acc["platform"] not in found:
            acc["owner"] = owner
            found[acc["platform"]] = acc
    return list(found.values())


def of_project(project, platform=None):
    """Every account of the project: typed by the expert + found on the selected websites."""
    out, seen = [], set()
    pool = list(project.get("social_accounts") or [])
    if not project.get("accounts_curated"):     # the expert never reviewed the list: use all found
        for u in project.get("urls", []):
            if u.get("selected", True):
                pool += [dict(a, owner=a.get("owner") or u.get("owner")) for a in (u.get("socials") or [])]
        pool += list(project.get("crawl_socials") or [])
    for a in pool:
        key = (a.get("platform"), (a.get("handle") or "").lower())
        if key in seen or (platform and a.get("platform") != platform):
            continue
        seen.add(key)
        out.append(a)
    return out
