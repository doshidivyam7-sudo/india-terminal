"""Posts from a fixed list of official and news accounts on X, added to the news wire.

Read-only, through the official X API with the app's own credentials
(data/x_credentials.json). X bills per post read, so this module is deliberately
frugal: it asks only for posts newer than the last one seen, polls slowly, and
stops for the month at a cap you set in data/x_settings.json.
"""
import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import httpx

from . import news, nse

log = logging.getLogger("xfeed")
API = "https://api.x.com"
CREDS = nse.DATA_DIR / "x_credentials.json"
SETTINGS = nse.DATA_DIR / "x_settings.json"
DEFAULTS = {
    "handles": ["DeItaone", "REDBOXINDIA", "RBI", "SEBI_India", "FinMinIndia", "PIB_India", "NSEIndia", "BSEIndia",
                "CNBCTV18Live", "NDTVProfitIndia", "ETMarkets", "CNBC_Awaaz", "moneycontrolcom", "ReutersIndia"],
    "poll_minutes": 15,
    "monthly_post_cap": 2000,
}
status = {"state": "starting", "detail": "", "last_poll": None, "posts_this_month": 0, "cap": DEFAULTS["monthly_post_cap"],
          "handles": [], "unknown_handles": []}


def settings() -> dict:
    if not SETTINGS.exists():
        SETTINGS.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")
    try:
        return {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    except ValueError:
        return dict(DEFAULTS)


def _state() -> dict:
    st = nse.cache_get("x:state", 400 * 86400) or {}
    month = time.strftime("%Y-%m")
    if st.get("month") != month:
        st.update(month=month, posts=0)
    st.setdefault("ids", {})
    st.setdefault("since", {})
    return st


class Stop(Exception):
    """Polling cannot continue for now; the message says why."""

    def __init__(self, state: str, detail: str, wait: float):
        super().__init__(detail)
        self.state, self.detail, self.wait = state, detail, wait


def _check(r: httpx.Response) -> dict:
    if r.status_code == 402:
        raise Stop("needs credits", "X accepted the credentials but the developer account has no credits. "
                   "Add credits or a paid plan in the X developer console; the terminal retries every 30 minutes.", 1800)
    if r.status_code == 429:
        reset = float(r.headers.get("x-rate-limit-reset", time.time() + 900))
        raise Stop("rate limited", "X rate limit reached; waiting for it to reset.", max(60, reset - time.time()))
    if r.status_code in (401, 403):
        raise Stop("rejected", f"X rejected the request ({r.status_code}). Check the keys in data/x_credentials.json "
                   "and that the app is attached to a project.", 3600)
    r.raise_for_status()
    return r.json()


async def poll_once(client: httpx.AsyncClient) -> None:
    cfg, st = settings(), _state()
    status.update(cap=cfg["monthly_post_cap"], posts_this_month=st["posts"])
    if st["posts"] >= cfg["monthly_post_cap"]:
        raise Stop("monthly cap reached", f"Read {st['posts']} posts this month, the cap set in data/x_settings.json. "
                   "Polling resumes next month, or raise the cap.", 6 * 3600)
    from . import secret
    creds = {k: secret.reveal(v) if isinstance(v, str) else v for k, v in json.loads(CREDS.read_text(encoding="utf-8")).items()}
    tok = await client.post(f"{API}/oauth2/token", auth=(creds["consumer_key"], creds["consumer_secret"]),
                            data={"grant_type": "client_credentials"})
    if tok.status_code != 200:
        raise Stop("rejected", "X did not accept the consumer key and secret in data/x_credentials.json.", 3600)
    headers = {"Authorization": f"Bearer {tok.json()['access_token']}"}

    handles = [h.lstrip("@") for h in cfg["handles"]]
    missing = [h for h in handles if h.lower() not in st["ids"]]
    if missing:
        body = _check(await client.get(f"{API}/2/users/by", params={"usernames": ",".join(missing[:100])}, headers=headers))
        for u in body.get("data", []):
            st["ids"][u["username"].lower()] = [u["id"], u["username"]]
        status["unknown_handles"] = [e.get("value") for e in body.get("errors", [])]
        nse.cache_put("x:state", st)

    for h in handles:
        if h.lower() not in st["ids"] or st["posts"] >= cfg["monthly_post_cap"]:
            continue
        uid, name = st["ids"][h.lower()]
        params = {"max_results": 5, "exclude": "retweets,replies", "tweet.fields": "created_at"}
        if st["since"].get(uid):
            params["since_id"] = st["since"][uid]
        body = _check(await client.get(f"{API}/2/users/{uid}/tweets", params=params, headers=headers))
        posts = body.get("data", [])
        st["posts"] += len(posts)
        now = time.time()
        for p in posts:
            text = " ".join(p["text"].split())
            try:
                ts = datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")).timestamp()
            except (KeyError, ValueError):
                ts = now
            nse.db.execute("INSERT OR IGNORE INTO news VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (f"x{p['id']}", "@" + name, "X", text[:400], f"https://x.com/{name}/status/{p['id']}", ts, now, news.tag(text)))
        if posts:
            st["since"][uid] = max(posts, key=lambda p: int(p["id"]))["id"]
        nse.db.commit()
        nse.cache_put("x:state", st)
        await asyncio.sleep(1)
    status.update(state="live", detail="", posts_this_month=st["posts"],
                  handles=[v[1] for k, v in st["ids"].items() if k in {h.lower() for h in handles}])


async def poll_forever() -> None:
    if not CREDS.exists():
        status.update(state="not set up", detail="No X credentials. Put the consumer key and secret in data/x_credentials.json.")
        return
    async with httpx.AsyncClient(timeout=25) as client:
        while True:
            wait = settings()["poll_minutes"] * 60
            try:
                await poll_once(client)
            except Stop as stop:
                status.update(state=stop.state, detail=stop.detail)
                wait = stop.wait
            except Exception as exc:
                status.update(state="error", detail=f"{type(exc).__name__}: {exc}"[:200])
            status["last_poll"] = time.time()
            await asyncio.sleep(max(120, wait))
