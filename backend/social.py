"""Posts from public Telegram channels and Bluesky accounts, added to the news wire.

Free and without login: Telegram publishes a public web preview of every public
channel (t.me/s/<channel>), and Bluesky has a free public API. Many market
accounts that live on X mirror their posts to one of these.

Which channels to follow is set in data/social_settings.json.
"""
import asyncio
import html
import json
import re
import time
from datetime import datetime

import httpx

from . import news, nse

SETTINGS = nse.DATA_DIR / "social_settings.json"
DEFAULTS = {
    # Walter Bloomberg's Telegram channel (33.9K subscribers; same advertising contact as his Bluesky profile).
    "telegram": {"WalterBloomberg": "Walter Bloomberg", "Indiaredboxglobal": "RedBox India"},
    "bluesky": {},
    "poll_seconds": 60,
}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
           "Accept-Language": "en-IN,en;q=0.9"}
status = {"last_poll": None, "sources": {}, "polls": 0}

MSG_RE = re.compile(r'data-post="([^"/]+)/(\d+)".*?(?:<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>).*?<time datetime="([^"]+)"', re.S)


def settings() -> dict:
    if not SETTINGS.exists():
        SETTINGS.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")
    try:
        return {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    except ValueError:
        return dict(DEFAULTS)


def _text(fragment: str) -> str:
    t = re.sub(r"<br\s*/?>", " ", fragment)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"\s*\(?@\w+\)?\s*$", "", t)    # drop the channel's own sign-off, e.g. (@WalterBloomberg)


def _store(rows: list) -> int:
    added, now = 0, time.time()
    for nid, source, title, link, ts in rows:
        cur = nse.db.execute("INSERT OR IGNORE INTO news VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (nid, source, "SOC", title[:400], link, ts, now, news.tag(title)))
        added += cur.rowcount
    nse.db.commit()
    return added


async def _telegram(client: httpx.AsyncClient, channel: str, label: str) -> int:
    r = await client.get(f"https://t.me/s/{channel}")
    r.raise_for_status()
    rows = []
    for ch, msg_id, body, when in MSG_RE.findall(r.text):
        text = _text(body or "")
        if not text:
            continue
        try:
            ts = datetime.fromisoformat(when).timestamp()
        except ValueError:
            ts = time.time()
        rows.append((f"tg:{ch}:{msg_id}", f"{label} (Telegram)", text, f"https://t.me/{ch}/{msg_id}", ts))
    return await asyncio.to_thread(_store, rows)


async def _bluesky(client: httpx.AsyncClient, handle: str, label: str) -> int:
    r = await client.get("https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed",
                         params={"actor": handle, "limit": 30, "filter": "posts_no_replies"})
    r.raise_for_status()
    rows = []
    for item in r.json().get("feed", []):
        post = item.get("post", {})
        rec = post.get("record", {})
        text = re.sub(r"\s+", " ", rec.get("text") or "").strip()
        if not text:
            continue
        try:
            ts = datetime.fromisoformat(rec["createdAt"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError):
            ts = time.time()
        rkey = post.get("uri", "").rsplit("/", 1)[-1]
        rows.append((f"bsky:{handle}:{rkey}", f"{label} (Bluesky)", text, f"https://bsky.app/profile/{handle}/post/{rkey}", ts))
    return await asyncio.to_thread(_store, rows)


async def poll_forever() -> None:
    async with httpx.AsyncClient(headers=HEADERS, timeout=25, follow_redirects=True) as client:
        while True:
            cfg = settings()
            jobs = [(f"telegram:{c}", _telegram(client, c, label)) for c, label in cfg["telegram"].items()]
            jobs += [(f"bluesky:{h}", _bluesky(client, h, label)) for h, label in cfg["bluesky"].items()]
            for name, job in jobs:
                try:
                    added = await job
                    status["sources"][name] = {"ok": True, "added": status["sources"].get(name, {}).get("added", 0) + added}
                except Exception as exc:
                    status["sources"][name] = {"ok": False, "error": f"{type(exc).__name__}"}
            status["last_poll"] = time.time()
            status["polls"] += 1
            await asyncio.sleep(max(30, cfg["poll_seconds"]))
