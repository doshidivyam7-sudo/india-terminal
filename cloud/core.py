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
LOG_DAYS = 8                # the weekly digest looks back 7 days
EVENTS = []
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
    st.pop("today", None)
    st["log"] = [e for e in st.get("log", []) + EVENTS if e["t"] >= time.time() - LOG_DAYS * 86400]
    EVENTS.clear()
    STATE.write_text(json.dumps(st, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def log(kind: str, **fields) -> None:
    """Remember an event for the wrap, the morning brief and the weekly digest (kept LOG_DAYS days in state.json)."""
    EVENTS.append({"t": time.time(), "day": today(), "at": now_ist().strftime("%Y-%m-%d %H:%M"), "k": kind,
                   **{k: v for k, v in fields.items() if v not in (None, "")}})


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
    _log_events(watch)


def _log_events(watch: set) -> None:
    """Wrap the alert functions so each event is also logged for the digests (the laptop reads its database instead)."""
    from backend import mgmt, notify

    def wrap(name, record):
        orig = getattr(notify, name)
        if getattr(orig, "_logged", False):
            return

        def fn(*a, **kw):
            try:
                record(*a, **kw)
            except Exception:
                pass
            return orig(*a, **kw)
        fn._logged = True
        setattr(notify, name, fn)

    def filing(symbol, company, summary, published, link="", source="NSE"):
        if symbol in watch:
            log("filing", sym=symbol, text=summary[:300], pub=published, link=link)
            m = mgmt.classify(summary)
            if m:
                log("mgmt", sym=symbol, role=m["role_label"], action=m["action"], person=m["person"])

    def flag(f):
        if f.get("severity") == "HIGH" or f.get("symbol") in watch:
            log("flag", sym=f.get("symbol"), co=f.get("company"), label=f.get("label"), sev=f.get("severity"), link=f.get("link"))

    def order(ev):
        log(ev["kind"].lower(), sym=ev.get("symbol"), co=ev.get("company"), value_cr=ev.get("value_cr"), ratio=ev.get("ratio"), link=ev.get("link"))

    def growth(ev):
        log("growth", sym=ev.get("symbol"), co=ev.get("company"), kind=ev.get("kind"), what=ev.get("what"), value_cr=ev.get("value_cr"),
            ratio=ev.get("ratio"), link=ev.get("link"))

    def insider(ev):
        side, cat = (ev.get("side") or "").lower(), (ev.get("category") or "").lower()
        buy = "buy" in side or "purchase" in side or "acqui" in side
        if ev.get("symbol") in watch or (buy and ("promoter" in cat or "director" in cat)):
            log("insider", sym=ev.get("symbol"), person=ev.get("person"), cat=ev.get("category"), side=ev.get("side"), value=ev.get("value"), buy=buy)

    def holding(kind, d):
        if kind == "pledge" or d.get("symbol") in watch:
            log(kind, sym=d.get("symbol"), client=d.get("client"), side=d.get("side"), qty=d.get("qty"), price=d.get("price"),
                now=d.get("now"), before=d.get("before"), qe=d.get("qe"), promoter=d.get("promoter"), promoter_chg=d.get("promoter_chg"))

    def funding(ev):
        log("funding", sym=ev.get("symbol"), co=ev.get("company"), kind=ev.get("kind"), stage=ev.get("stage"), amount_cr=ev.get("amount_cr"),
            dilution=ev.get("dilution_pct"))

    wrap("on_filing", filing)
    wrap("on_flag", flag)
    wrap("on_order", order)
    wrap("on_growth", growth)
    wrap("on_insider", insider)
    wrap("on_holding", holding)
    wrap("on_funding", funding)
    wrap("on_offer_doc", lambda company, doc_type: log("offer", co=company, doc=doc_type))
    wrap("on_price_alert", lambda symbol, op, level, price: log("price", sym=symbol, op=op, level=level, price=price))
    wrap("on_fda", lambda ev: log("fda", sym=ev.get("symbol"), firm=ev.get("firm"), cls=ev.get("classification")))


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
