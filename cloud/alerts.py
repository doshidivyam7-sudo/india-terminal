"""India Terminal's Telegram alerts on GitHub Actions.

    python cloud/alerts.py check     # new filings: order wins, MoUs, your names' filings, red flags, fund raising,
                                     # capex / acquisitions, management changes
    python cloud/alerts.py brief     # weekdays 08:45 IST: results-day preview and the morning brief
    python cloud/alerts.py wrap      # weekdays 16:15 IST: the evening wrap
    python cloud/alerts.py weekly    # Saturdays 10:00 IST: the weekly digest

Every alert is built by the terminal's own code (backend/notify.py, redflags, funding, growth, mgmt, orderparse), so
it reads the same as on the laptop. Keys come from GitHub secrets: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, PRIVATE_KEY.
Without them it is a dry run that prints what it would send.

What was already sent is kept in cloud/state.json. The first run only records what is there and sends nothing."""
import io
import re
import sys
import time
from datetime import timedelta
from email.utils import parsedate_to_datetime

import feedparser

import core
import market
import owners
import phone
from core import IST, now_ist

NSE_API = "https://www.nseindia.com/api/corporate-announcements"
BSE_FEED = "https://www.bseindia.com/data/xml/announcements.xml"
FRESH_HOURS = 24            # never alert on filings older than this
PDF_BUDGET = 25             # PDFs read per run at most; the rest wait for the next run
FUND_WORDS = re.compile(r"preferential|warrant|qualified institution|\bqip\b|rights issue|allotment of|fccb|fund rais", re.I)


# ---- the feeds ----------------------------------------------------------------------------------------------------
def nse_items(c) -> list[dict]:
    """Today's and yesterday's whole lists, main board and SME: a run every 15 minutes must not rely on the newest 20."""
    rows, now = [], now_ist()
    for idx in ("equities", "sme"):
        for d in (now, now - timedelta(days=1)):
            day = d.strftime("%d-%m-%Y")
            r = c.get(NSE_API, params={"index": idx, "from_date": day, "to_date": day})
            r.raise_for_status()
            data = r.json()
            rows += data if isinstance(data, list) else []
            time.sleep(1)
    out = []
    for x in rows:
        text = " ".join((x.get("attchmntText") or "").split())
        out.append({"source": "NSE", "symbol": (x.get("symbol") or "").strip() or None,
                    "company": (x.get("sm_name") or x.get("symbol") or "").strip(),
                    "summary": f"{(x.get('desc') or 'Announcement').strip()} | {text}",
                    "link": x.get("attchmntFile") or "", "published": (x.get("sort_date") or "").strip()})
    return out


def bse_items(c) -> list[dict]:
    from backend import universe
    r = c.get(BSE_FEED, headers={"Referer": "https://www.bseindia.com/"})
    r.raise_for_status()
    out = []
    for e in feedparser.parse(r.content).entries:
        title = (e.get("title") or "").strip()
        m = re.match(r"^(.*?)\s*\((\d{6})\)\s*$", title)
        company = (m.group(1) if m else title).strip()
        try:
            pub = parsedate_to_datetime(e.get("published")).astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            pub = now_ist().strftime("%Y-%m-%d %H:%M:%S")
        out.append({"source": "BSE", "symbol": universe.symbol_for_name(company), "company": company,
                    "summary": f"BSE {m.group(2) if m else ''} | " + re.sub(r"\s+", " ", e.get("summary") or "").strip(),
                    "link": e.get("link") or "", "published": pub})
    return out


# ---- helpers ------------------------------------------------------------------------------------------------------
def pdf_text(c, link: str) -> str:
    if not link.lower().endswith(".pdf"):
        return ""
    try:
        r = c.get(link, timeout=60)
        if r.status_code != 200 or r.content[:4] != b"%PDF":
            return ""
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(r.content)).pages[:8])[:20000]
    except Exception:
        return ""


def usdinr(c) -> float:
    from backend import orderparse
    try:
        r = c.get("https://query1.finance.yahoo.com/v8/finance/chart/INR=X?range=1d&interval=1d", timeout=15)
        return float(r.json()["chart"]["result"][0]["meta"]["regularMarketPrice"])
    except Exception:
        return orderparse.USDINR


_yahoo: dict = {}


def yahoo(symbol: str | None) -> dict:
    """Revenue over the last four quarters (crore) and shares outstanding, from Yahoo. Cached per run."""
    if not symbol:
        return {}
    if symbol in _yahoo:
        return _yahoo[symbol]
    out = {}
    try:
        import yfinance as yf
        t = yf.Ticker(symbol + ".NS")
        q = t.quarterly_income_stmt
        if q is not None and not q.empty and "Total Revenue" in q.index:
            vals = list(q.loc["Total Revenue"].dropna().values[:4])
            if len(vals) == 4:
                out["ttm_rev_cr"] = round(sum(vals) / 1e7, 1)
        try:
            out["shares"] = float(t.fast_info["shares"])
        except Exception:
            pass
    except Exception:
        pass
    _yahoo[symbol] = out
    return out


# ---- the check ----------------------------------------------------------------------------------------------------
def check() -> int:
    from backend import funding, growth, mgmt, notify, orderparse, redflags
    st = core.load_state()
    first_run = "seen" not in st
    for k in ("seen", "flags"):
        st.setdefault(k, {})
    private = core.load_private()
    core.wire(private)
    core.load_universe()
    fresh_after = (now_ist() - timedelta(hours=FRESH_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    errors = 0
    with core.client() as c:
        try:
            if phone.run(c, st, private):                     # your messages to the bot, answered first
                core.save_private(private)
                core.wire(private)
        except Exception as exc:
            print(f"Phone commands failed: {type(exc).__name__}: {str(exc)[:120]}")
        watch = notify._watch()
        print(f"Watching {len(watch)} of your names.")
        items = []
        for name, fn in (("NSE", nse_items), ("BSE", bse_items)):
            try:
                got = fn(c)
                items += got
                print(f"{name}: {len(got)} filings")
            except Exception as exc:
                errors += 1
                print(f"{name} feed failed: {type(exc).__name__}: {str(exc)[:120]}")
        new = []
        for it in items:
            it["key"] = it["link"] or f"{it['source']}|{it['company']}|{it['published']}"
            if it["key"] not in st["seen"]:
                new.append(it)
        if first_run:
            for it in new:
                st["seen"][it["key"]] = time.time()
            st["last_check"] = now_ist().strftime("%Y-%m-%d %H:%M IST")
            core.save_state(st)
            print(f"First run: recorded {len(new)} filings without sending anything.")
            return 0
        # the same filing often arrives from NSE and BSE: BSE copies of a company NSE already carried are skipped
        nse_syms = {it["symbol"] for it in items if it["source"] == "NSE" and it["symbol"]}
        rate, budget, done = None, PDF_BUDGET, 0
        for it in sorted(new, key=lambda it: it["published"]):
            if it["published"] < fresh_after or (it["source"] == "BSE" and it["symbol"] in nse_syms):
                st["seen"][it["key"]] = time.time()          # old backlog, or a duplicate: record, never alert
                continue
            summary, sym, company, link, pub = it["summary"], it["symbol"], it["company"], it["link"], it["published"]
            kind = orderparse.kind_of(summary)
            gro = growth.classify(summary)
            fund = funding.parse(summary) if FUND_WORDS.search(summary) else None
            needs_pdf = bool(kind or gro)
            if needs_pdf and budget <= 0:
                continue                                      # wait for the next run; not marked as seen
            st["seen"][it["key"]] = time.time()
            done += 1
            mine = sym in watch
            if mine:                                          # the likely reason, for a volume alert later today
                st.setdefault("latest", {})[sym] = [pub, orderparse.headline(summary)]

            # 1. any filing by your names (setting "filings"), as the laptop sends it
            notify.on_filing(sym, company, summary, pub, link, it["source"])
            # 2. management: a new CEO / CFO / COO at your names
            mgmt.on_filing(sym, company, summary, pub, link, it["source"])
            # 3. red flags: one per company, kind and day
            for code, label, sev in redflags.classify(summary):
                fkey = f"{sym or company}|{code}|{pub[:10]}"
                if fkey in st["flags"]:
                    continue
                st["flags"][fkey] = time.time()
                flag = {"symbol": sym, "company": company, "published": pub, "code": code, "label": label,
                        "severity": sev, "detail": redflags._detail(summary), "link": link}
                notify.on_flag(flag)
            # 4. fund raising
            if fund:
                y = yahoo(sym) if fund.get("shares") else {}
                out = y.get("shares")
                dil = round(fund["shares"] / (out + fund["shares"]) * 100, 2) if fund.get("shares") and out else None
                if dil is not None and dil > 60:
                    dil = None
                notify.on_funding({"symbol": sym, "company": company, "filed": pub[:10], **fund, "dilution_pct": dil, "link": link})
            # 5. order wins / MoUs and capex / acquisitions: the value is read from the PDF
            if needs_pdf:
                budget -= 1
                rate = rate or usdinr(c)
                text = pdf_text(c, link)
                val, note, snip = orderparse.order_value(summary + " " + text, rate)
                rev = yahoo(sym).get("ttm_rev_cr") if val else None
                ratio = round(val / rev * 100, 1) if val and rev else None
                if kind:
                    ev = {"kind": kind, "symbol": sym, "company": company, "filed": pub[:10], "value_cr": val, "ttm_rev_cr": rev,
                          "ratio": ratio, "link": link, "note": note, "snippet": snip, "summary": orderparse.headline(summary)}
                    notify.on_order(ev)
                elif gro:
                    gkey = f"{sym or company}|{pub[:10]}|{gro[0]}"
                    if gkey not in st["flags"]:
                        st["flags"][gkey] = time.time()
                        ev = {"kind": gro[0], "what": gro[1], "symbol": sym, "company": company, "filed": pub[:10], "value_cr": val,
                              "ttm_rev_cr": rev, "ratio": ratio, "link": link, "snippet": snip, "summary": growth._head(summary)[:250]}
                        notify.on_growth(ev)
        waiting = sum(1 for it in new if it["key"] not in st["seen"])
        owners.run(c, st, watch)                              # insider trades, pledges, deals, shareholding, gurus
        if market.run(c, st, private, watch):                 # prices, breakers, volume, FDA, SEBI
            core.save_private(private)
        sent = core.flush(c)
    st["last_check"] = now_ist().strftime("%Y-%m-%d %H:%M IST")
    core.save_state(st)
    print(f"Read {done} new filings, sent {sent} message(s)." + (f" {waiting} wait for the next run." if waiting else ""))
    return 1 if errors == 2 else 0                            # fail the run only when both feeds failed


# ---- the scheduled messages (cloud/digests.py) ----------------------------------------------------------------------
def digest(job: str):
    def run() -> int:
        import digests
        return digests.run(job)
    return run


def phone_job() -> int:
    """One message from your phone, passed on by the Cloudflare Worker (PHONE_UPDATE), answered straight away."""
    import json
    import os
    upd = json.loads(os.environ.get("PHONE_UPDATE") or "{}")
    if not upd.get("text"):
        return 0
    st, private = core.load_state(), core.load_private()
    core.wire(private)
    core.load_universe()
    with core.client() as c:
        if phone.reply_all(c, [upd["text"][:300]], st, private):
            core.save_private(private)
    return 0


def webhook_job() -> int:
    import os
    with core.client() as c:
        return phone.webhook(c, os.environ.get("PHONE_UPDATE") or "")


def due() -> list[str]:
    """The scheduled messages whose time has come and that have not gone out today, so any run sends them, whatever
    started it (GitHub's own schedule is often late or missing; the Cloudflare clock may start the run instead)."""
    now, st = now_ist(), core.load_state()
    mins = now.hour * 60 + now.minute
    jobs = []
    if now.weekday() < 5 and 8 * 60 + 40 <= mins < 12 * 60:
        jobs.append("brief")
    if now.weekday() < 5 and 16 * 60 + 15 <= mins < 21 * 60:
        jobs.append("wrap")
    if now.weekday() == 5 and 10 * 60 <= mins < 20 * 60:
        jobs.append("weekly")
    return [j for j in jobs if st.get(f"{j}_sent") != now.strftime("%Y-%m-%d")]


if __name__ == "__main__":
    job = sys.argv[1] if len(sys.argv) > 1 else "check"
    code = {"check": check, "brief": digest("brief"), "wrap": digest("wrap"), "weekly": digest("weekly"),
            "phone": phone_job, "webhook": webhook_job}[job]()
    if job == "check":
        for j in due():
            print(f"Due now: {j}")
            digest(j)()
    sys.exit(code)
