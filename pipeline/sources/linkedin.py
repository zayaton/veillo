"""LinkedIn company pages (REST API, JSON), with the expert's access token (Community Management API).

Which pages? The linkedin.com/company/<name> links found on the websites or typed by the expert.

    GET https://api.linkedin.com/rest/organizations?q=vanityName&vanityName=<name>   -> organization id
    GET https://api.linkedin.com/rest/posts?q=author&author=urn:li:organization:<id>&count=50
    GET https://api.linkedin.com/rest/networkSizes/urn:li:organization:<id>?edgeType=COMPANY_FOLLOWED_BY_MEMBER
Headers: LinkedIn-Version: YYYYMM (a recent month) and X-Restli-Protocol-Version: 2.0.0.
The followers count is kept as a figure at every update (a time series).
"""
import datetime as dt
from urllib.parse import quote

import requests

from pipeline.sources import accounts, keys
from pipeline.sources.common import doc, metric, since

API = "https://api.linkedin.com/rest"


def collect(project, ctx):
    k = keys.key(ctx, "linkedin")
    if not k:
        raise RuntimeError("no LinkedIn key: connect LinkedIn on the Connected accounts page")
    headers = keys.linkedin_headers(k["access_token"])
    cutoff = since(ctx.get("days", 183))
    pages = accounts.of_project(project, "linkedin")
    docs, metrics = [], []
    if not pages:
        ctx["log"]("LinkedIn: no company page found on the websites (add one in Social media accounts)")
    for a in pages:
        vanity = a["handle"].split("/", 1)[-1]
        r = requests.get(f"{API}/organizations", params={"q": "vanityName", "vanityName": vanity}, headers=headers, timeout=20)
        orgs = r.json().get("elements") if r.status_code == 200 else None
        if not orgs:
            ctx["log"](f"LinkedIn: the page {vanity} could not be read ({keys._explain(r)[:90]})")
            continue
        urn = f"urn:li:organization:{orgs[0]['id']}"
        owner = a.get("owner") or orgs[0].get("localizedName") or vanity
        r = requests.get(f"{API}/networkSizes/{quote(urn, safe='')}", params={"edgeType": "COMPANY_FOLLOWED_BY_MEMBER"},
                         headers=headers, timeout=20)
        if r.status_code == 200 and r.json().get("firstDegreeSize") is not None:
            metrics.append(metric("linkedin", owner, "linkedin_followers", dt.date.today(), r.json()["firstDegreeSize"],
                                  "followers", label=f"LinkedIn followers ({vanity})"))
        r = requests.get(f"{API}/posts", params={"q": "author", "author": urn, "count": 50}, headers=headers, timeout=20)
        if r.status_code != 200:
            ctx["log"](f"LinkedIn: the posts of {vanity} could not be read ({keys._explain(r)[:90]})")
            continue
        n = 0
        for p in r.json().get("elements") or []:
            text = p.get("commentary") or ""
            when = dt.datetime.utcfromtimestamp((p.get("publishedAt") or p.get("createdAt") or 0) / 1000)
            if not text or when < cutoff:
                continue
            docs.append(doc("social", "linkedin", "json", url=f"https://www.linkedin.com/feed/update/{p['id']}",
                            title=text[:120], text=text, author=vanity, owner=a.get("owner"),
                            published_at=when.isoformat(timespec="seconds"), news_source="LinkedIn · " + vanity,
                            domain="www.linkedin.com"))
            n += 1
        ctx["log"](f"LinkedIn: {n} posts by {vanity}")
    return {"docs": docs, "metrics": metrics}
