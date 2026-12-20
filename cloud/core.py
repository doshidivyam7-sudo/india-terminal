"""Shared plumbing for the GitHub jobs: settings, your private data (encrypted in the repo), what was already sent
(cloud/state.json), Telegram, and the terminal's own modules set up to run without your laptop.

The terminal's alert functions (backend/notify.py and friends) are used as they are. Only three things are swapped:
  - notify.settings()  -> cloud/settings.json + the Telegram keys from GitHub secrets
  - notify._watch()    -> your watchlist, holdings and funnel from cloud/private.enc
  - notify.send()      -> collected here and sent at the end of the run
so every alert reads exactly as it does on the laptop."""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

IST = timezone(timedelta(hours=5, minutes=30))
CLOUD = ROOT / "cloud"
STATE = CLOUD / "state.json"
SETTINGS = CLOUD / "settings.json"
PRIVATE = CLOUD / "private.enc"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
           "Referer": "https://www.nseindia.com/"}
KEEP_DAYS = 10
OUTBOX: list[tuple[str, bool]] = []


def now_ist() -> datetime:
    return datetime.now(IST)


def today() -> str:
    return now_ist().strftime("%Y-%m-%d")


def client() -> httpx.Client:
    return httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True)


# ---- state: what was already sent -----------------------------------------------------------------------------------
def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    for k in ("seen", "flags", "marks"):
        st[k] = {key: v for key, v in st.get(k, {}).items() if v >= cutoff}
    st["today"] = [e for e in st.get("today", []) if e.get("day") == today()]
    STATE.write_text(json.dumps(st, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def note_today(st: dict, kind: str, **fields) -> None:
    """Remember an event for the evening wrap."""
    st.setdefault("today", []).append({"day": today(), "kind": kind, **fields})


# ---- your private data --------------------------------------------------------------------------------------------
def load_private() -> dict:
    key = os.environ.get("PRIVATE_KEY")
    if not key or not PRIVATE.exists():
        print("No PRIVATE_KEY secret (or no cloud/private.enc): running without your watchlist and holdings.")
        return {}
    from cryptography.fernet import Fernet
    return json.loads(Fernet(key.encode()).decrypt(PRIVATE.read_bytes()))


def save_private(data: dict) -> None:
    key = os.environ.get("PRIVATE_KEY")
    if not key:
        return
    from cryptography.fernet import Fernet
    PRIVATE.write_bytes(Fernet(key.encode()).encrypt(json.dumps(data, default=str).encode()))


def watch_set(private: dict) -> set:
    s = {r["symbol"] for r in private.get("watchlist", []) if r.get("symbol")}
    s |= {r["symbol"] for r in private.get("holdings", []) if r.get("symbol")}
    s |= {r["symbol"] for r in private.get("funnel", []) if r.get("symbol") and r.get("stage") != "DROP"}
    return s


# ---- settings -----------------------------------------------------------------------------------------------------
def settings() -> dict:
    from backend import notify
    try:
        cfg = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    return {**notify.DEFAULTS, **cfg, "token": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            "chat_id": os.environ.get("TELEGRAM_CHAT_ID") or None}


# ---- the terminal's modules, wired for GitHub ---------------------------------------------------------------------
def wire(private: dict) -> None:
    """Point the terminal's notify module at GitHub's settings, your watchlist and the outbox."""
    from backend import guru, notify
    guru.FILE = CLOUD / "gurus.json"                  # the laptop's super-investor list (public names only)
    watch = watch_set(private)
    notify.settings = settings
    notify._watch = lambda: watch

    def send(text: str, html: bool = False) -> None:
        for part in notify.split(text):
            OUTBOX.append((part, html))
    notify.send = send


def load_universe() -> None:
    """NSE's symbol master, so BSE filings (names only) map to NSE symbols the same way the terminal does."""
    import asyncio
    from backend import universe
    try:
        asyncio.run(universe.load())
        print(f"Universe: {len(universe.master)} NSE symbols")
    except Exception as exc:
        print(f"Universe load failed: {type(exc).__name__}")


# ---- Telegram -----------------------------------------------------------------------------------------------------
def telegram(c: httpx.Client, text: str, html: bool = True) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("[dry run, no Telegram keys]\n" + text + "\n")
        return True
    payload = {"chat_id": chat, "text": text[:4096], "disable_web_page_preview": True}
    if html:
        payload["parse_mode"] = "HTML"
    for _ in range(4):
        r = c.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=30)
        if r.status_code == 400 and "parse_mode" in payload:        # bad markup: send it as plain text
            payload.pop("parse_mode")
            continue
        if r.status_code == 429:
            time.sleep(float(r.json().get("parameters", {}).get("retry_after", 5)) + 1)
            continue
        if r.status_code != 200:
            print(f"Telegram answered {r.status_code}")            # the body may echo the request, so it is not printed
        return r.status_code == 200
    return False


def flush(c: httpx.Client) -> int:
    """Send everything the terminal's alert functions queued during this run, in order."""
    sent = 0
    while OUTBOX:
        text, html = OUTBOX.pop(0)
        if telegram(c, text, html):
            sent += 1
        time.sleep(0.4)
    return sent
