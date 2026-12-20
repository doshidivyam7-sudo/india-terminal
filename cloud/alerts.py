"""India Terminal alerts on GitHub Actions: order wins and MoUs from NSE and BSE sent to Telegram, plus an evening wrap.

    python cloud/alerts.py check     # look for new order wins / MoUs and send them
    python cloud/alerts.py wrap      # send the evening wrap of today's order wins / MoUs

Keys come from environment variables (GitHub Actions secrets), never from the repo:
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
Without them it runs as a dry run and prints what it would send.

What has been sent is kept in cloud/state.json, which the workflow commits back, so nothing is sent twice. The first
run only records what is already there and sends nothing, so an empty state never floods the chat with old filings."""
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import feedparser
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import orderparse  # noqa: E402  (pure module: no database, no network)

IST = timezone(timedelta(hours=5, minutes=30))
STATE = Path(__file__).resolve().parent / "state.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
           "Referer": "https://www.nseindia.com/"}
NSE_API = "https://www.nseindia.com/api/corporate-announcements"
BSE_FEED = "https://www.bseindia.com/data/xml/announcements.xml"
FRESH_HOURS = 24            # never alert on filings older than this
KEEP_DAYS = 10              # how long a sent link is remembered
MAX_PER_RUN = 15            # PDFs read per run at most; the rest wait for the next run


def now_ist() -> datetime:
    return datetime.now(IST)


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    st["seen"] = {k: v for k, v in st.get("seen", {}).items() if v >= cutoff}
    today = now_ist().strftime("%Y-%m-%d")
    st["today"] = [e for e in st.get("today", []) if e.get("day") == today]
    STATE.write_text(json.dumps(st, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def norm_name(name: str) -> str:
    n = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower())
    n = re.sub(r"\b(ltd|limited|the|india|co|company|corporation|corp|pvt|private)\b", " ", n)
    return " ".join(n.split())


# ---- reading the feeds --------------------------------------------------------------------------------------------
def nse_items(c: httpx.Client) -> list[dict]:
    """Today's and yesterday's whole lists, main board and SME: a run every 15 minutes must not rely on the newest 20."""
    rows, today = [], now_ist()
    for idx in ("equities", "sme"):
        for d in (today, today - timedelta(days=1)):
            day = d.strftime("%d-%m-%Y")
            r = c.get(NSE_API, params={"index": idx, "from_date": day, "to_date": day})
            r.raise_for_status()
            data = r.json()
            rows += data if isinstance(data, list) else []
            time.sleep(1)
    out = []
    for x in rows:
        published = (x.get("sort_date") or "").strip()
        text = " ".join((x.get("attchmntText") or "").split())
        summary = f"{(x.get('desc') or 'Announcement').strip()} | {text}"
        out.append({"source": "NSE", "symbol": (x.get("symbol") or "").strip() or None,
                    "company": (x.get("sm_name") or x.get("symbol") or "").strip(), "summary": summary,
                    "link": x.get("attchmntFile") or "", "published": published})
    return out


def bse_items(c: httpx.Client) -> list[dict]:
    r = c.get(BSE_FEED, headers={"Referer": "https://www.bseindia.com/"})
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries:
        title = (e.get("title") or "").strip()
        m = re.match(r"^(.*?)\s*\((\d{6})\)\s*$", title)
        try:
            pub = parsedate_to_datetime(e.get("published")).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            pub = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        out.append({"source": "BSE", "symbol": None, "company": (m.group(1) if m else title).strip(),
                    "summary": f"BSE {m.group(2) if m else ''} | " + re.sub(r"\s+", " ", e.get("summary") or "").strip(),
                    "link": e.get("link") or "", "published": pub})
    return out


def pdf_text(c: httpx.Client, link: str) -> str:
    if not link.lower().endswith(".pdf"):
        return ""
    try:
        r = c.get(link, timeout=60)
        if r.status_code != 200 or r.content[:4] != b"%PDF":
            return ""
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(r.content))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:8])[:20000]
    except Exception:
        return ""


def usdinr(c: httpx.Client) -> float:
    try:
        r = c.get("https://query1.finance.yahoo.com/v8/finance/chart/INR=X?range=1d&interval=1d", timeout=15)
        return float(r.json()["chart"]["result"][0]["meta"]["regularMarketPrice"])
    except Exception:
        return orderparse.USDINR


def ttm_revenue_cr(symbol: str | None) -> float | None:
    """Revenue over the last four quarters, in crore, from Yahoo. None when Yahoo has no clean four quarters."""
    if not symbol:
        return None
    try:
        import yfinance as yf
        q = yf.Ticker(symbol + ".NS").quarterly_income_stmt
        if q is None or q.empty or "Total Revenue" not in q.index:
            return None
        vals = list(q.loc["Total Revenue"].dropna().values[:4])
        return round(sum(vals) / 1e7, 1) if len(vals) == 4 else None
    except Exception:
        return None


# ---- Telegram -----------------------------------------------------------------------------------------------------
def telegram(c: httpx.Client, text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("[dry run, no Telegram keys]\n" + text + "\n")
        return True
    base = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    for _ in range(3):
        r = c.post(base, json=payload, timeout=30)
        if r.status_code == 400 and "parse_mode" in payload:        # bad markup: send it as plain text
            payload.pop("parse_mode")
            continue
        if r.status_code == 429:
            time.sleep(float(r.json().get("parameters", {}).get("retry_after", 5)) + 1)
            continue
        if r.status_code != 200:
            print(f"Telegram answered {r.status_code}")         # the body may echo the request, so it is not printed
        return r.status_code == 200
    return False


# ---- the two jobs -------------------------------------------------------------------------------------------------
def check() -> int:
    st = load_state()
    first_run = "seen" not in st
    st.setdefault("seen", {})
    st.setdefault("today", [])
    fresh_after = (now_ist() - timedelta(hours=FRESH_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    sent = errors = 0
    with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as c:
        items = []
        for name, fn in (("NSE", nse_items), ("BSE", bse_items)):
            try:
                got = fn(c)
                items += got
                print(f"{name}: {len(got)} filings in the feed")
            except Exception as exc:
                errors += 1
                print(f"{name} feed failed: {type(exc).__name__}: {str(exc)[:120]}")
        todo = []
        for it in items:
            kind = orderparse.kind_of(it["summary"])
            key = it["link"] or f"{it['source']}|{it['company']}|{it['published']}"
            if not kind or key in st["seen"]:
                continue
            it["kind"], it["key"] = kind, key
            todo.append(it)
        nse_names = {norm_name(it["company"]) for it in todo if it["source"] == "NSE"}
        nse_names |= {norm_name(e.get("company", "")) for e in st["today"] if e.get("source") == "NSE"}
        if first_run:
            for it in todo:
                st["seen"][it["key"]] = time.time()
            print(f"First run: recorded {len(todo)} existing order wins / MoUs without sending them.")
            save_state(st)
            return 0
        live = []
        for it in sorted(todo, key=lambda it: it["published"]):
            if it["published"] < fresh_after or (it["source"] == "BSE" and norm_name(it["company"]) in nse_names):
                st["seen"][it["key"]] = time.time()             # old backlog, or NSE already carried it: record, never alert
            else:
                live.append(it)
        todo = live
        rate = usdinr(c) if todo else orderparse.USDINR
        for it in todo[:MAX_PER_RUN]:
            st["seen"][it["key"]] = time.time()
            text = pdf_text(c, it["link"])
            val, note, snip = orderparse.order_value(it["summary"] + " " + text, rate)
            rev = ttm_revenue_cr(it["symbol"]) if val else None
            ev = {"kind": it["kind"], "symbol": it["symbol"], "company": it["company"], "filed": it["published"][:10],
                  "value_cr": val, "ttm_rev_cr": rev, "ratio": round(val / rev * 100, 1) if val and rev else None,
                  "link": it["link"], "note": note, "snippet": snip, "summary": orderparse.headline(it["summary"])}
            if telegram(c, orderparse.message(ev)):
                sent += 1
                st["today"].append({"day": now_ist().strftime("%Y-%m-%d"), "source": it["source"],
                                    **{k: ev[k] for k in ("kind", "symbol", "company", "value_cr", "ratio", "link")}})
            time.sleep(1)
        waiting = max(0, len(todo) - MAX_PER_RUN)
    st["last_check"] = now_ist().strftime("%Y-%m-%d %H:%M IST")
    save_state(st)
    print(f"Sent {sent} alert(s)." + (f" {waiting} more wait for the next run." if waiting else ""))
    return 1 if errors == 2 else 0                              # fail the run only when both feeds failed


def wrap() -> int:
    st = load_state()
    day = now_ist()
    if st.get("wrap_sent") == day.strftime("%Y-%m-%d"):
        print("The wrap was already sent today.")
        return 0
    h, inr = orderparse.h, orderparse.inr
    out = [f"<b>EVENING WRAP | {day.strftime('%a %d %b %Y')}</b>"]
    with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as c:
        idx = []
        for name, sym in (("Nifty 50", "^NSEI"), ("Sensex", "^BSESN"), ("Nifty Bank", "^NSEBANK")):
            try:
                m = c.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1d&interval=1d").json()["chart"]["result"][0]["meta"]
                last, prev = m["regularMarketPrice"], m.get("chartPreviousClose") or m.get("previousClose")
                idx.append(f"{name:11}{inr(last, 2):>12}{(last / prev - 1) * 100:>+8.2f}%")
            except Exception:
                pass
        if idx:
            out.append("<b>Market</b>\n<pre>" + h("\n".join(idx)) + "</pre>")
        today = [e for e in st.get("today", []) if e.get("day") == day.strftime("%Y-%m-%d")]
        for kind, title in (("ORDER", "Order wins"), ("MOU", "MoUs")):
            rows = sorted((e for e in today if e.get("kind") == kind), key=lambda e: (e.get("ratio") or -1, e.get("value_cr") or -1), reverse=True)
            if rows:
                lines = []
                for e in rows[:12]:
                    size = f"Rs {inr(e['value_cr'], 1 if e['value_cr'] < 100 else 0)} cr" if e.get("value_cr") else "value not stated"
                    if e.get("ratio") is not None:
                        size += f", {e['ratio']:.1f}% of revenue"
                    lines.append(f'• <a href="{h(e["link"])}">{h(e.get("symbol") or e.get("company"))}</a>: {h(size)}')
                out.append(f"<b>{title} ({len(rows)})</b>\n" + "\n".join(lines))
        if not today:
            out.append("No order wins or MoUs were alerted today.")
        out.append(f"<i>Sent from GitHub. Last check {h(st.get('last_check', 'not yet'))}.</i>")
        ok = telegram(c, "\n\n".join(out))
    if ok:
        st["wrap_sent"] = day.strftime("%Y-%m-%d")
        save_state(st)
    return 0 if ok else 1


if __name__ == "__main__":
    job = sys.argv[1] if len(sys.argv) > 1 else "check"
    sys.exit({"check": check, "wrap": wrap}[job]())
