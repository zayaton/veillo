"""Facebook pages and Instagram business accounts (Meta Graph API, JSON), with the expert's token.

Which accounts? The ones found on the websites' footers or typed by the expert (accounts.py).

Facebook: the posts of each brand's page
    GET https://graph.facebook.com/v23.0/<page>/posts
        ?fields=message,created_time,permalink_url,shares,
                reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0)
        &since=<unix time>&limit=50
    Reading a page you don't manage needs Meta's "Page Public Content Access" feature.

Instagram: "Business Discovery" lets a business account read another business account's posts
    GET https://graph.facebook.com/v23.0/<YOUR ig user id>
        ?fields=business_discovery.username(<brand>){followers_count,media_count,
                media.limit(50){caption,timestamp,permalink,like_count,comments_count}}
    The followers count is also kept as a figure (a point of a time series) at every update.
"""
import datetime as dt

import requests

from pipeline.sources import accounts, keys
from pipeline.sources.common import doc, iso_date, metric, since


def _get(url, params):
    r = requests.get(url, params=params, timeout=20)
    if r.status_code != 200:
        raise RuntimeError(keys._explain(r))
    return r.json()


def facebook(project, ctx):
    k = keys.key(ctx, "facebook")
    if not k:
        raise RuntimeError("no Facebook key: connect Facebook on the Connected accounts page")
    pages = accounts.of_project(project, "facebook")
    start = int(since(ctx.get("days", 183)).timestamp())
    out = []
    if not pages:
        ctx["log"]("Facebook: no brand page found on the websites (add one in Social media accounts)")
    for a in pages:
        try:
            data = _get(f"{keys.GRAPH}/{a['handle']}/posts", {
                "fields": "message,created_time,permalink_url,shares,reactions.summary(total_count).limit(0),"
                          "comments.summary(total_count).limit(0)",
                "since": start, "limit": 50, "access_token": k["access_token"]})
        except RuntimeError as e:
            ctx["log"](f"Facebook: the page {a['handle']} could not be read ({str(e)[:90]})")
            continue
        n = 0
        for p in data.get("data") or []:
            if not p.get("message"):
                continue
            eng = ((p.get("reactions") or {}).get("summary") or {}).get("total_count", 0) \
                + ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0) \
                + (p.get("shares") or {}).get("count", 0)
            out.append(doc("social", "facebook", "json", url=p.get("permalink_url") or f"https://www.facebook.com/{p['id']}",
                           title=p["message"][:120], text=p["message"], author=a["handle"], owner=a.get("owner"),
                           published_at=iso_date(p.get("created_time")), news_source="Facebook · " + a["handle"],
                           domain="www.facebook.com", engagement=eng))
            n += 1
        ctx["log"](f"Facebook: {n} posts on the page {a['handle']}")
    return {"docs": out, "metrics": []}


def instagram(project, ctx):
    k = keys.key(ctx, "instagram")
    if not k:
        raise RuntimeError("no Instagram key: connect Instagram on the Connected accounts page")
    profiles = accounts.of_project(project, "instagram")
    cutoff = since(ctx.get("days", 183)).isoformat()
    today = dt.date.today().isoformat()
    docs, metrics = [], []
    if not profiles:
        ctx["log"]("Instagram: no brand account found on the websites (add one in Social media accounts)")
    for a in profiles:
        user = a["handle"].lstrip("@")
        fields = (f"business_discovery.username({user}){{followers_count,media_count,"
                  "media.limit(50){caption,timestamp,permalink,like_count,comments_count}}")
        try:
            data = _get(f"{keys.GRAPH}/{k['ig_user_id']}", {"fields": fields, "access_token": k["access_token"]})
        except RuntimeError as e:
            ctx["log"](f"Instagram: @{user} could not be read ({str(e)[:90]}); only business accounts can be")
            continue
        bd = data.get("business_discovery") or {}
        owner = a.get("owner") or user
        if bd.get("followers_count") is not None:
            metrics.append(metric("instagram", owner, "instagram_followers", today, bd["followers_count"], "followers",
                                  label=f"Instagram followers (@{user})"))
        n = 0
        for m in (bd.get("media") or {}).get("data") or []:
            ts = iso_date(m.get("timestamp"))
            if not m.get("caption") or (ts and ts < cutoff):
                continue
            docs.append(doc("social", "instagram", "json", url=m.get("permalink"), title=m["caption"][:120],
                            text=m["caption"], author=user, owner=a.get("owner"), published_at=ts,
                            news_source="Instagram · @" + user, domain="www.instagram.com",
                            engagement=(m.get("like_count") or 0) + (m.get("comments_count") or 0)))
            n += 1
        ctx["log"](f"Instagram: {n} posts by @{user}, {bd.get('followers_count', '?')} followers")
    return {"docs": docs, "metrics": metrics}
