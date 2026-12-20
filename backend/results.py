"""Quarterly results straight from the exchange: the structured data (XBRL) companies file with NSE.

Since 2025 results are filed through SEBI's "Integrated Filing"; earlier quarters came through
NSE's older results service. Both carry the same tagged figures for the quarter in a context
called "OneD", in rupees. This module:

  * watches the integrated-filing list every 20 seconds and reads each new result as it lands;
  * builds each company's quarter history on demand (newest ~12 quarters), so a fresh result can
    be compared year-on-year and quarter-on-quarter within seconds;
  * computes EBITDA, margins and growth (and NII / pre-provision profit for lenders).
"""
import asyncio
import re
import time
from datetime import datetime

import httpx

from . import nse

API_NEW = "https://www.nseindia.com/api/integrated-filing-results"
API_OLD = "https://www.nseindia.com/api/corporates-financial-results"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
           "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
           "Referer": "https://www.nseindia.com/companies-listing/corporate-integrated-filing"}
POLL_SECONDS = 15
CRORE = 1e7

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS results (
        symbol TEXT, basis TEXT, qe TEXT, company TEXT,
        revenue REAL, other_income REAL, total_income REAL, expenses REAL, finance REAL, dep REAL,
        exceptional REAL, pbt REAL, tax REAL, pat REAL, pat_owners REAL, eps REAL,
        interest_earned REAL, interest_expended REAL, ppop REAL, provisions REAL,
        bank INTEGER, filed TEXT, seen REAL, url TEXT,
        PRIMARY KEY (symbol, basis, qe));
    CREATE INDEX IF NOT EXISTS results_seen ON results (seen);
    """
)
nse.db.commit()
status = {"last_poll": None, "last_error": None, "polls": 0, "new_today": 0}
subscribers_hook = []          # callables(symbol, company, basis, qe) when structured figures arrive
filed_hooks = []               # callables(symbol, company, source, summary, link, published) when a results filing appears

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS results_filed (
        key TEXT PRIMARY KEY, symbol TEXT, company TEXT, source TEXT, summary TEXT, link TEXT, published TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS results_filed_seen ON results_filed (seen);
    """
)
nse.db.commit()

RESULT_RE = re.compile(r"(financial results?|unaudited results|audited results|standalone and consolidated results|results for the (quarter|half|year))", re.I)
NOT_RESULT_RE = re.compile(r"(to consider|will be held|is scheduled|scheduled to be held|intimation of (the )?board|prior intimation|newspaper|"
                           r"published in|results? published|copies of (the )?(financial )?results|copy of (the )?(financial )?results|advertisement|"
                           r"publication|trading window|press release|earnings call|con\.? ?call|conference call|investor meet|presentation|"
                           r"transcript|recording|audio)", re.I)


def is_result_filing(summary: str) -> bool:
    """A filing that carries the results themselves (not a notice of a meeting, a newspaper copy or a call)."""
    s = summary or ""
    return bool(RESULT_RE.search(s)) and not NOT_RESULT_RE.search(s)


def catch_up(hours: float = 8) -> int:
    """Results filings stored without being announced (the first read after a restart stores quietly): note them now.
    Alerts for these go out only if they are still fresh enough (the summary hooks check the age)."""
    rows = nse.db.execute(
        "SELECT symbol, company, summary, published, link, feed FROM filings WHERE fetched > ? AND feed IN ('ANN', 'BSE', 'RES')",
        (time.time() - hours * 3600,)).fetchall()
    n = 0
    for symbol, company, summary, published, link, feed in rows:
        text = re.sub(r"^BSE \d+ \| ", "", summary or "")
        if not is_result_filing(text):
            continue
        src = "BSE" if feed == "BSE" else "NSE"
        key = f"{symbol or company}|{published[:10]}|{src}"
        if nse.db.execute("SELECT 1 FROM results_filed WHERE key = ?", (key,)).fetchone():
            continue
        note_filing(symbol, company, summary, published, link or "", src)
        n += 1
    return n


async def catch_up_forever() -> None:
    import asyncio
    await asyncio.sleep(60)
    while True:
        try:
            status["caught_up"] = status.get("caught_up", 0) + await asyncio.to_thread(catch_up)
        except Exception:
            pass
        await asyncio.sleep(120)


def note_filing(symbol, company, summary, published, link="", source="NSE") -> None:
    """Called for every new live filing: record and announce the ones that are results."""
    if not is_result_filing(summary):
        return
    key = f"{symbol or company}|{published[:10]}|{source}"
    cur = nse.db.execute("INSERT OR IGNORE INTO results_filed VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (key, symbol, company, source, summary[:400], link, published, time.time()))
    nse.db.commit()
    if cur.rowcount:
        for hook in filed_hooks:
            try:
                hook(symbol, company, source, summary, link, published)
            except Exception:
                pass

# figure -> tags to try, in order (non-banks use the first family, banks the in-capmkt bank family)
TAGS = {
    "revenue": ["RevenueFromOperations", "InterestEarned"],
    "other_income": ["OtherIncome"],
    "total_income": ["Income", "TotalIncome"],
    "expenses": ["Expenses", "ExpenditureExcludingProvisionsAndContingencies"],
    "finance": ["FinanceCosts"],
    "dep": ["DepreciationDepletionAndAmortisationExpense"],
    "exceptional": ["ExceptionalItemsBeforeTax", "ExceptionalItems"],
    "pbt": ["ProfitBeforeTax", "ProfitLossFromOrdinaryActivitiesBeforeTax"],
    "tax": ["TaxExpense"],
    "pat": ["ProfitLossForPeriod", "ProfitLossForThePeriod"],
    "pat_owners": ["ProfitOrLossAttributableToOwnersOfParent", "ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates"],
    "eps": ["BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "BasicEarningsLossPerShareFromContinuingOperations",
            "BasicEarningsPerShareAfterExtraordinaryItems", "BasicEarningsPerShareBeforeExtraordinaryItems"],
    "interest_earned": ["InterestEarned"],
    "interest_expended": ["InterestExpended"],
    "ppop": ["OperatingProfitBeforeProvisionAndContingencies"],
    "provisions": ["ProvisionsOtherThanTaxAndContingencies"],
}
FACT_RE = re.compile(r'<[\w-]+:(\w+)\s+[^>]*?contextRef="OneD"[^>]*>([^<]*)<')
COLS = list(TAGS) + ["bank"]


def parse(xml: str) -> dict:
    facts = {}
    for name, val in FACT_RE.findall(xml):
        facts.setdefault(name, val.strip())
    out = {}
    for key, names in TAGS.items():
        for n in names:
            try:
                v = float(facts[n])
            except (KeyError, ValueError):
                continue
            out[key] = v if key == "eps" else v / CRORE
            break
    out["bank"] = 1 if "InterestEarned" in facts else 0
    if out.get("pat_owners") == 0 and out.get("pat"):
        out.pop("pat_owners")          # many companies leave this blank (0)
    return out


def _qe(text: str) -> str | None:
    for fmt in ("%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(text.strip().title(), fmt).strftime("%Y-%m-%d")
        except (ValueError, AttributeError):
            pass
    return None


def _store(symbol, basis, qe, company, fig, filed, url) -> bool:
    if not fig.get("revenue") and not fig.get("pat"):
        return False
    vals = [fig.get(c) for c in COLS]
    cur = nse.db.execute(
        f"INSERT OR REPLACE INTO results (symbol, basis, qe, company, {', '.join(COLS)}, filed, seen, url) VALUES ({', '.join('?' * (len(COLS) + 7))})",
        (symbol, basis, qe, company, *vals, filed, time.time(), url))
    nse.db.commit()
    return bool(cur.rowcount)


def _have(symbol, basis, qe) -> bool:
    return bool(nse.db.execute("SELECT 1 FROM results WHERE symbol = ? AND basis = ? AND qe = ?", (symbol, basis, qe)).fetchone())


# ---------------------------------------------------------------- history for one company
_hist_lock = asyncio.Lock()


async def ensure_history(symbol: str, client: httpx.AsyncClient | None = None, quarters: int = 12) -> None:
    """Load a company's recent quarters (both bases) from NSE, once a day at most."""
    symbol = symbol.upper()
    if nse.cache_get(f"res:hist:{symbol}", 86400) is not None:
        return
    async with _hist_lock:
        if nse.cache_get(f"res:hist:{symbol}", 86400) is not None:
            return
        own = client is None
        client = client or httpx.AsyncClient(headers=HEADERS, timeout=40, follow_redirects=True)
        try:
            todo = []
            r = await client.get(API_NEW, params={"index": "equities", "symbol": symbol, "type": "Integrated Filing- Financials"})
            for x in (r.json().get("data") or []) if r.status_code == 200 else []:
                qe, basis = _qe(x.get("qe_Date") or ""), (x.get("consolidated") or "Standalone").strip()
                if qe and x.get("xbrl", "").endswith(".xml") and "Financial" in (x.get("type") or ""):
                    todo.append((qe, basis, x.get("cmName") or symbol, x.get("creation_Date") or "", x["xbrl"]))
            newest_new = min((q for q, *_ in todo), default="9999")
            r = await client.get(API_OLD, params={"index": "equities", "symbol": symbol, "period": "Quarterly"})
            for x in (r.json() if r.status_code == 200 and r.content[:1] == b"[" else []):
                qe, basis = _qe(x.get("toDate") or ""), (x.get("consolidated") or "Standalone").replace("Non-Consolidated", "Standalone").strip()
                if qe and qe < newest_new and (x.get("xbrl") or "").endswith(".xml"):
                    todo.append((qe, basis, x.get("companyName") or symbol, x.get("broadCastDate") or "", x["xbrl"]))
            todo.sort(reverse=True)
            seen, picked = set(), []
            for item in todo:                       # newest N quarters per basis, one filing each
                key = (item[0], item[1])
                if key in seen or sum(1 for q, b in seen if b == item[1]) >= quarters:
                    continue
                seen.add(key)
                picked.append(item)
            for qe, basis, company, filed, url in picked:
                if _have(symbol, basis, qe):
                    continue
                try:
                    x = await client.get(url)
                    if x.status_code == 200:
                        fig = await asyncio.to_thread(parse, x.text)
                        await asyncio.to_thread(_store, symbol, basis, qe, company, fig, filed, url)
                except Exception:
                    pass
                await asyncio.sleep(0.3)
            nse.cache_put(f"res:hist:{symbol}", {"t": time.time(), "n": len(picked)})
        finally:
            if own:
                await client.aclose()


# ---------------------------------------------------------------- live watch
_seen_seq: set[str] = set()
_hist_queue: asyncio.Queue = asyncio.Queue()


async def poll_forever() -> None:
    await asyncio.sleep(10)
    async with httpx.AsyncClient(headers=HEADERS, timeout=40, follow_redirects=True) as client:
        asyncio.create_task(_history_worker(client))
        first = True
        while True:
            try:
                rows = []
                for index in ("equities", "sme"):            # main board and SME board
                    r = await client.get(API_NEW, params={"index": index, "type": "Integrated Filing- Financials"})
                    rows += (r.json().get("data") or []) if r.status_code == 200 else []
                for x in rows:
                    seq = str(x.get("seq_Id") or x.get("xbrl"))
                    if seq in _seen_seq:
                        continue
                    _seen_seq.add(seq)
                    qe, basis, sym = _qe(x.get("qe_Date") or ""), (x.get("consolidated") or "Standalone").strip(), (x.get("symbol") or "").upper()
                    if not (qe and sym and (x.get("xbrl") or "").endswith(".xml")):
                        continue
                    if _have(sym, basis, qe) and first:
                        continue
                    xr = await client.get(x["xbrl"])
                    if xr.status_code != 200:
                        continue
                    fig = await asyncio.to_thread(parse, xr.text)
                    stored = await asyncio.to_thread(_store, sym, basis, qe, x.get("cmName") or sym, fig, x.get("creation_Date") or "", x["xbrl"])
                    if stored:
                        await _hist_queue.put(sym)             # fetch comparatives so YoY shows within seconds
                        if not first:
                            status["new_today"] += 1
                            for hook in subscribers_hook:
                                try:
                                    hook(sym, x.get("cmName") or sym, basis, qe)
                                except Exception:
                                    pass
                status["last_error"] = None
            except Exception as exc:
                status["last_error"] = type(exc).__name__
            first = False
            status["last_poll"] = time.time()
            status["polls"] += 1
            await asyncio.sleep(POLL_SECONDS)


async def _history_worker(client: httpx.AsyncClient) -> None:
    while True:
        sym = await _hist_queue.get()
        try:
            await ensure_history(sym, client)
        except Exception:
            pass


# ---------------------------------------------------------------- analysis
def _rows(symbol: str, basis: str | None) -> tuple[str, list[dict]]:
    have = {b for (b,) in nse.db.execute("SELECT DISTINCT basis FROM results WHERE symbol = ?", (symbol,)).fetchall()}
    if not have:
        return "", []
    basis = basis if basis in have else ("Consolidated" if "Consolidated" in have else sorted(have)[0])
    keys = ["qe", "company"] + COLS + ["filed", "url"]
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM results WHERE symbol = ? AND basis = ? ORDER BY qe", (symbol, basis)).fetchall()]
    for r in rows:
        if r["bank"]:
            if r.get("interest_earned") is not None and r.get("interest_expended") is not None:
                r["nii"] = r["interest_earned"] - r["interest_expended"]
        else:
            parts = [r.get(k) for k in ("pbt", "finance", "dep")]
            if all(p is not None for p in parts):
                r["ebitda"] = r["pbt"] - (r.get("exceptional") or 0) + r["finance"] + r["dep"] - (r.get("other_income") or 0)
        rev = r.get("revenue")
        if rev:
            if r.get("ebitda") is not None:
                r["ebitda_m"] = r["ebitda"] / rev * 100
            if r.get("pat") is not None:
                r["pat_m"] = r["pat"] / rev * 100
    by_qe = {r["qe"]: r for r in rows}

    def shift(qe, months):
        d = datetime.strptime(qe, "%Y-%m-%d")
        y, m = d.year, d.month - months
        while m <= 0:
            m += 12
            y -= 1
        last = {3: 31, 6: 30, 9: 30, 12: 31}.get(m)
        return f"{y:04d}-{m:02d}-{last:02d}" if last else None

    def g(a, b):
        return (a / b - 1) * 100 if a is not None and b and b > 0 else None

    for r in rows:
        ly, pq = by_qe.get(shift(r["qe"], 12)), by_qe.get(shift(r["qe"], 3))
        for k in ("revenue", "ebitda", "nii", "ppop", "provisions", "pat", "eps"):
            r[f"{k}_yoy"] = g(r.get(k), ly.get(k)) if ly else None
            r[f"{k}_qoq"] = g(r.get(k), pq.get(k)) if pq else None
        if ly and r.get("ebitda_m") is not None and ly.get("ebitda_m") is not None:
            r["ebitda_m_yoy_bps"] = (r["ebitda_m"] - ly["ebitda_m"]) * 100
    return basis, rows


def company(symbol: str, basis: str | None = None) -> dict:
    b, rows = _rows(symbol.upper(), basis)
    bases = [x for (x,) in nse.db.execute("SELECT DISTINCT basis FROM results WHERE symbol = ?", (symbol.upper(),)).fetchall()]
    return {"symbol": symbol.upper(), "basis": b, "bases": bases, "rows": rows[-12:]}


def _filed_ts(text: str) -> float:
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M"):
        try:
            return datetime.strptime((text or "").strip().title(), fmt).timestamp()
        except ValueError:
            pass
    return 0.0


def latest(hours: float = 48, limit: int = 300) -> dict:
    """Each company's newest quarter, if NSE received it within the window, newest filing first."""
    since = time.time() - hours * 3600
    syms = [r[0] for r in nse.db.execute("SELECT DISTINCT symbol FROM results WHERE seen > ?", (since,)).fetchall()]
    out = []
    for sym in syms:
        b, rows = _rows(sym, None)                 # consolidated where available
        if not rows:
            continue
        row = rows[-1]
        filed = _filed_ts(row.get("filed"))
        if filed < since:
            continue
        out.append({"symbol": sym, "basis": b, "seen": filed, **row})
    out.sort(key=lambda r: r["seen"], reverse=True)
    # results filed on NSE or BSE whose structured figures have not arrived yet
    have = {r["symbol"]: r["seen"] for r in out}
    keys = ("symbol", "company", "source", "summary", "link", "published", "seen")
    pending = []
    for row in nse.db.execute(f"SELECT {', '.join(keys)} FROM results_filed WHERE seen > ? ORDER BY published DESC", (since,)).fetchall():
        d = dict(zip(keys, row))
        pub = _filed_ts(datetime.strptime(d["published"], "%Y-%m-%d %H:%M:%S").strftime("%d-%b-%Y %H:%M:%S")) if d["published"] else 0
        if d["symbol"] and d["symbol"] in have and have[d["symbol"]] >= pub - 6 * 3600:
            continue                                   # figures already in the table above
        if any(p["symbol"] == d["symbol"] and d["symbol"] for p in pending):
            continue
        pending.append(d)
    return {"items": out[:limit], "pending": pending[:200], **status}
