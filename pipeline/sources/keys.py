"""Access keys of the social networks: what each one needs, where the expert gets it, how we test it.

The expert pastes their keys on the "Connected accounts" page (storage/credentials.py keeps them
encrypted). The connectors then call `key(ctx, platform)`: the expert's key first, the .env key
as a fallback (handy for the demo machine).

    platform    what the expert gives                          what we read with it
    ---------   --------------------------------------------   -----------------------------------------
    youtube     API key (Google Cloud)                         video search + viewers' comments
    reddit      client id + secret of a "script" app           posts that mention the brands
    bluesky     handle + app password                          posts that mention the brands
    x           Bearer token (X developer portal, paid tier)   recent posts that mention the brands
    facebook    Page access token (Graph API)                  posts of the brands' Facebook pages
    instagram   access token + YOUR Instagram business id      the brands' posts (Business Discovery)
    tiktok      client key + secret (Research API)             videos that mention the brands
    linkedin    access token (Community Management API)        posts of the brands' company pages
"""
import datetime as dt
import os

import requests

GRAPH = "https://graph.facebook.com/" + os.environ.get("META_GRAPH_VERSION", "v23.0")
TIMEOUT = 15

PLATFORMS = {
    "youtube": {
        "label": "YouTube", "color": "#E62117",
        "fields": [("api_key", "API key", True)],
        "env": {"api_key": "YOUTUBE_API_KEY"},
        "brings": "Search every video about the brands and read what viewers say in the comments.",
        "steps": ["Open console.cloud.google.com and create a project",
                  "Enable “YouTube Data API v3” in APIs & Services",
                  "Credentials → Create credentials → API key, then paste it here"],
        "link": "https://console.cloud.google.com/apis/library/youtube.googleapis.com",
        "cost": "Free (10 000 units a day)"},
    "reddit": {
        "label": "Reddit", "color": "#FF4500",
        "fields": [("client_id", "Client ID", False), ("client_secret", "Client secret", True)],
        "env": {"client_id": "REDDIT_CLIENT_ID", "client_secret": "REDDIT_CLIENT_SECRET"},
        "brings": "Posts and discussions that mention your company and your competitors.",
        "steps": ["Log in on reddit.com, open reddit.com/prefs/apps",
                  "“Create another app…”, choose the type “script”",
                  "The client ID is under the app's name; copy the secret too"],
        "link": "https://www.reddit.com/prefs/apps", "cost": "Free"},
    "bluesky": {
        "label": "Bluesky", "color": "#1185FE",
        "fields": [("handle", "Your handle", False), ("app_password", "App password", True)],
        "env": {"handle": "BLUESKY_HANDLE", "app_password": "BLUESKY_APP_PASSWORD"},
        "brings": "Posts that mention your company and your competitors.",
        "steps": ["Settings → Privacy and security → App passwords",
                  "“Add app password”, name it Veillo",
                  "Paste your handle (you.bsky.social) and the password"],
        "link": "https://bsky.app/settings/app-passwords", "cost": "Free"},
    "x": {
        "label": "X (Twitter)", "color": "#0F1419",
        "fields": [("bearer_token", "Bearer token", True)],
        "env": {"bearer_token": "X_BEARER_TOKEN"},
        "brings": "Recent posts that mention the brands, with likes, reposts and replies.",
        "steps": ["Open developer.x.com and sign in with your company's X account",
                  "Create a project and an app (reading posts needs the Basic plan or above)",
                  "Keys and tokens → Bearer token → Generate, then paste it here"],
        "link": "https://developer.x.com/en/portal/dashboard", "cost": "Paid by X (Basic plan or above)"},
    "facebook": {
        "label": "Facebook", "color": "#1877F2",
        "fields": [("access_token", "Access token", True)],
        "env": {"access_token": "META_ACCESS_TOKEN"},
        "brings": "Posts of the brands' Facebook pages, with reactions, comments and shares.",
        "steps": ["Open developers.facebook.com, create an app of type “Business”",
                  "Graph API Explorer: choose your app, add pages_read_engagement (and Page Public Content Access to read other brands' pages)",
                  "Generate an access token (a long-lived one lasts 60 days) and paste it here"],
        "link": "https://developers.facebook.com/tools/explorer/", "cost": "Free · reading other brands' pages needs Meta's review"},
    "instagram": {
        "label": "Instagram", "color": "#D62976",
        "fields": [("access_token", "Access token", True), ("ig_user_id", "Your Instagram business account ID", False)],
        "env": {"access_token": "META_ACCESS_TOKEN", "ig_user_id": "INSTAGRAM_USER_ID"},
        "brings": "The brands' latest posts, likes, comments and followers (Business Discovery).",
        "steps": ["Your Instagram must be a Business or Creator account, linked to a Facebook page",
                  "In the Graph API Explorer, add instagram_basic and generate a token",
                  "Ask GET me/accounts?fields=instagram_business_account: that number is your account ID"],
        "link": "https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/business_discovery",
        "cost": "Free"},
    "tiktok": {
        "label": "TikTok", "color": "#111111",
        "fields": [("client_key", "Client key", False), ("client_secret", "Client secret", True)],
        "env": {"client_key": "TIKTOK_CLIENT_KEY", "client_secret": "TIKTOK_CLIENT_SECRET"},
        "brings": "Videos whose description mentions the brands, with views, likes and shares.",
        "steps": ["Apply for the Research API on developers.tiktok.com/products/research-api",
                  "Once accepted, open your research app",
                  "Copy the client key and the client secret here"],
        "link": "https://developers.tiktok.com/products/research-api/", "cost": "Free, on approval by TikTok"},
    "linkedin": {
        "label": "LinkedIn", "color": "#0A66C2",
        "fields": [("access_token", "Access token", True)],
        "env": {"access_token": "LINKEDIN_ACCESS_TOKEN"},
        "brings": "Posts of the company pages and their number of followers.",
        "steps": ["Open linkedin.com/developers and create an app linked to your company page",
                  "Request the “Community Management API” product",
                  "Auth → OAuth 2.0 tools → create a token with r_organization_social, paste it here"],
        "link": "https://www.linkedin.com/developers/apps", "cost": "Free, on approval by LinkedIn"},
}


def from_env(platform):
    spec = PLATFORMS[platform]
    vals = {f: os.environ.get(env) for f, env in spec["env"].items()}
    return vals if all(vals.values()) else None


def key(ctx, platform):
    """The fields for this platform: the expert's saved key, else the .env one, else None."""
    saved = ((ctx or {}).get("keys") or {}).get(platform)
    if saved and all(saved.get(f) for f, _, _ in PLATFORMS[platform]["fields"]):
        return saved
    return from_env(platform)


def connected(keys, platform):
    return bool(key({"keys": keys}, platform))


def linkedin_version():
    """LinkedIn wants a monthly API version (YYYYMM) less than a year old: we use 2 months ago."""
    d = dt.date.today().replace(day=1) - dt.timedelta(days=40)
    return d.strftime("%Y%m")


def linkedin_headers(token):
    return {"Authorization": f"Bearer {token}", "LinkedIn-Version": linkedin_version(),
            "X-Restli-Protocol-Version": "2.0.0"}


def tiktok_token(k):
    r = requests.post("https://open.tiktokapis.com/v2/oauth/token/", timeout=TIMEOUT,
                      headers={"Content-Type": "application/x-www-form-urlencoded"},
                      data={"client_key": k["client_key"], "client_secret": k["client_secret"],
                            "grant_type": "client_credentials"})
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or not data.get("access_token"):
        raise ValueError(data.get("error_description") or f"TikTok refused the keys (HTTP {r.status_code})")
    return data["access_token"]


# ------------------------------------------------------------------ "Test" button
def _explain(r):
    """A short reason from the API's error answer."""
    try:
        d = r.json()
    except ValueError:
        return f"HTTP {r.status_code}"
    err = d.get("error") if isinstance(d, dict) else None
    if isinstance(err, dict):
        return err.get("message") or str(err)[:160]
    for k in ("detail", "title", "message", "error_description", "error"):
        if isinstance(d, dict) and d.get(k):
            return str(d[k])[:160]
    return f"HTTP {r.status_code}"


def test(platform, k):
    """One real, cheap call with the keys. Returns (ok, message for the expert)."""
    try:
        if platform == "youtube":
            r = requests.get("https://www.googleapis.com/youtube/v3/videos", timeout=TIMEOUT,
                             params={"part": "id", "chart": "mostPopular", "maxResults": 1, "key": k["api_key"]})
            return (True, "Connected") if r.ok else (False, _explain(r))
        if platform == "reddit":
            r = requests.post("https://www.reddit.com/api/v1/access_token", timeout=TIMEOUT,
                              auth=(k["client_id"], k["client_secret"]), data={"grant_type": "client_credentials"},
                              headers={"User-Agent": "python:veillo-ci:1.0"})
            ok = r.ok and "access_token" in r.text
            return (True, "Connected") if ok else (False, _explain(r))
        if platform == "bluesky":
            r = requests.post("https://bsky.social/xrpc/com.atproto.server.createSession", timeout=TIMEOUT,
                              json={"identifier": k["handle"], "password": k["app_password"]})
            return (True, "Connected as @" + r.json().get("handle", k["handle"])) if r.ok else (False, _explain(r))
        if platform == "x":
            r = requests.get("https://api.x.com/2/users/by/username/XDevelopers", timeout=TIMEOUT,
                             headers={"Authorization": "Bearer " + k["bearer_token"]})
            if r.status_code == 403:
                return False, "The token works, but your X plan does not include reading posts"
            return (True, "Connected") if r.ok else (False, _explain(r))
        if platform == "facebook":
            r = requests.get(f"{GRAPH}/me", timeout=TIMEOUT, params={"fields": "id,name", "access_token": k["access_token"]})
            return (True, "Connected as " + r.json().get("name", "?")) if r.ok else (False, _explain(r))
        if platform == "instagram":
            r = requests.get(f"{GRAPH}/{k['ig_user_id']}", timeout=TIMEOUT,
                             params={"fields": "username", "access_token": k["access_token"]})
            return (True, "Connected as @" + r.json().get("username", "?")) if r.ok else (False, _explain(r))
        if platform == "tiktok":
            tiktok_token(k)
            return True, "Connected"
        if platform == "linkedin":
            r = requests.get("https://api.linkedin.com/rest/organizationAcls", timeout=TIMEOUT,
                             params={"q": "roleAssignee"}, headers=linkedin_headers(k["access_token"]))
            return (True, "Connected") if r.ok else (False, _explain(r))
    except requests.RequestException as e:
        return False, f"Could not reach {PLATFORMS[platform]['label']} ({e.__class__.__name__})"
    except (ValueError, KeyError) as e:
        return False, str(e)[:160]
    return False, "Unknown network"
