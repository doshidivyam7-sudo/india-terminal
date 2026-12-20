"""Results-season tools: what each company has to report to beat its own trend, its peers side by side as they
report, and a running record of how stocks actually moved after each verdict."""
import asyncio
import json
import re
import time
from datetime import datetime, timedelta

from . import filings, nse, results, rsum, universe, yahoo

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS reactions (
        key TEXT PRIMARY KEY, symbol TEXT, filed TEXT, label TEXT, score INTEGER, ref REAL, day0 REAL, day1 REAL, day5 REAL,
        move0 REAL, move1 REAL, move5 REAL, updated REAL);
    """
)
nse.db.commit()

status = {"reactions": 0, "last": None, "error": None}


def _avg(vals):
    v = [x for x in vals if x is not None and abs(x) < 300]
    return sum(v) / len(v) if len(v) >= 2 else None


def bar(sym: str) -> dict | None:
    """The figures that would match the company's own recent growth, for the quarter it is about to report."""
    b, rows = results._rows(sym, None)
    if not rows or len(rows) < 5:
        return None
    last = rows[-1]
    y, m = int(last["qe"][:4]), int(last["qe"][5:7])
    nxt = {3: f"{y}-06-30", 6: f"{y}-09-30", 9: f"{y}-12-31", 12: f"{y + 1}-03-31"}[m]
    year_ago = next((r for r in rows if r["qe"] == f"{int(nxt[:4]) - 1}{nxt[4:]}"), None)
    if not year_ago:
        return None
    out = {"symbol": sym, "basis": b, "quarter": nxt, "bank": bool(last.get("bank"))}
    rkey = "nii" if last.get("bank") else "revenue"
    for key in (rkey, "pat"):
        g = _avg([r.get(key + "_yoy") for r in rows[-4:]])
        base = year_ago.get(key)
        out[key + "_trend_yoy"] = round(g, 1) if g is not None else None
        out[key + "_year_ago"] = base
        out[key + "_bar"] = round(base * (1 + g / 100), 1) if base is not None and g is not None else None
    if not last.get("bank"):
        out["ebitda_m_last"] = last.get("ebitda_m")
        out["ebitda_m_year_ago"] = year_ago.get("ebitda_m")
    return out


HELD = re.compile(r"board meeting (?:is |will be )?(?:to be |scheduled to be )?held on\s*(?:\w+day,?\s*)?(\d{1,2}[-/ ][A-Za-z]{3,9}[-/ ,]+\d{4}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|[A-Za-z]{3,9} \d{1,2},? \d{4})", re.I)


def _date(text: str) -> str | None:
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%B %d, %Y", "%B %d %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text.strip().replace(",", ", ").replace(",  ", ", ") if "," in text and fmt.endswith(", %Y") else text.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def upcoming(days: int = 21) -> list[dict]:
    """Results meetings announced in filings, from today on."""
    today = datetime.now().strftime("%Y-%m-%d")
    ahead = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
    seen, out = set(), []
    for symbol, company, summary, published in nse.db.execute(
            "SELECT symbol, company, summary, published FROM filings WHERE published > date('now', '-50 day') "
            "AND lower(summary) LIKE '%board meeting%' AND lower(summary) LIKE '%result%' AND lower(summary) NOT LIKE 'outcome of board meeting%' "
            "ORDER BY published DESC").fetchall():
        m = HELD.search(summary)
        when = _date(m.group(1)) if m else None
        if not when or not (today <= when <= ahead):
            continue
        sym = symbol or universe.symbol_for_name(re.sub(r"\s+has informed.*$", "", company or "")) or universe.symbol_for_name(company or "")
        key = sym or company
        if key in seen:
            continue
        seen.add(key)
        out.append({"date": when, "symbol": sym, "company": company})
    return out


def preview(days: int = 21) -> list[dict]:
    """Companies with results meetings coming up, with the bar for each."""
    from . import notify
    watch = notify._watch()
    out = []
    for e in upcoming(days):
        b = bar(e["symbol"]) if e["symbol"] else None
        out.append({**e, **(b or {}), "has_history": bool(b), "mine": e["symbol"] in watch})
    out.sort(key=lambda r: (r["date"], not r["mine"], not r["has_history"]))
    return out


async def preview_async(days: int = 21) -> list[dict]:
    """As preview, after fetching the filed history of your names and the Nifty 500 names on the list."""
    from . import notify
    watch = notify._watch()
    for e in (await asyncio.to_thread(upcoming, days))[:60]:
        s = e["symbol"]
        if s and (s in watch or s in universe.members) and nse.cache_get("season:hist:" + s, 86400) is None:
            try:
                await asyncio.wait_for(results.ensure_history(s), 20)
            except Exception:
                pass
            nse.cache_put("season:hist:" + s, 1)
    return await asyncio.to_thread(preview, days)


async def peers_async(sym: str) -> dict:
    me = universe.members.get(sym.upper())
    industry = me["industry"] if me else None
    todo = [s for s in [sym.upper()] + [x for x, m in universe.members.items() if industry and m["industry"] == industry][:15]
            if nse.cache_get("season:hist:" + s, 86400) is None]
    gate = asyncio.Semaphore(4)                  # four companies at a time

    async def one(s):
        async with gate:
            try:
                await asyncio.wait_for(results.ensure_history(s), 15)
            except Exception:
                pass
            nse.cache_put("season:hist:" + s, 1)
    try:
        await asyncio.wait_for(asyncio.gather(*(one(s) for s in todo)), 20)
    except asyncio.TimeoutError:
        pass                                     # show what is on file; the rest fills in on the next look
    return await asyncio.to_thread(peers, sym)


def peers(sym: str) -> dict:
    """The company's industry peers in the Nifty 500, with their latest quarter and this season's verdict."""
    me = universe.members.get(sym.upper())
    industry = me["industry"] if me else None
    syms = [s for s, m in universe.members.items() if industry and m["industry"] == industry] or [sym.upper()]
    if sym.upper() not in syms:
        syms.append(sym.upper())
    feed = {i["symbol"]: i for i in rsum.feed(24 * 60, 2000)["items"] if i.get("symbol")}
    rows = []
    for s in syms:
        b, rs = results._rows(s, None)
        r = rs[-1] if rs else {}
        it = feed.get(s) or {}
        rows.append({"symbol": s, "name": (universe.members.get(s) or {}).get("name", s), "qe": r.get("qe"), "basis": b,
                     "revenue": r.get("nii") if r.get("bank") else r.get("revenue"), "revenue_yoy": r.get("nii_yoy") if r.get("bank") else r.get("revenue_yoy"),
                     "ebitda_m": r.get("ebitda_m"), "pat": r.get("pat"), "pat_yoy": r.get("pat_yoy"), "bank": bool(r.get("bank")),
                     "verdict": (it.get("verdict") or {}).get("label") if it else None, "filed": it.get("published"),
                     "since": ((it.get("px") or {}).get("since")) if it else None, "me": s == sym.upper()})
    rows.sort(key=lambda r: (r["qe"] or "", r["filed"] or ""), reverse=True)
    return {"symbol": sym.upper(), "industry": industry, "items": rows}


# ---------------------------------------------------------------- what the market did after each verdict
def _closes(sym: str) -> list[tuple[str, float]]:
    import yfinance as yf
    df = yf.download(yahoo.to_y(sym), period="6mo", interval="1d", auto_adjust=False, progress=False)
    if df is None or df.empty:
        return []
    c = df["Close"]
    if hasattr(c, "columns"):
        c = c.iloc[:, 0]
    return [(i.strftime("%Y-%m-%d"), float(v)) for i, v in c.dropna().items()]


def _fill(key, sym, filed, label, score_) -> bool:
    closes = _closes(sym)
    if len(closes) < 3:
        return False
    day = filed[:10]
    after_close = filed[11:16] >= "15:30"
    idx_ref = max((i for i, (d, _) in enumerate(closes) if d < day or (d == day and after_close)), default=None)
    if idx_ref is None:
        return False
    ref = closes[idx_ref][1]
    pick = lambda k: closes[idx_ref + k][1] if idx_ref + k < len(closes) else None
    d0, d1, d5 = pick(1), pick(2), pick(5)
    mv = lambda p: round((p / ref - 1) * 100, 2) if p else None
    nse.db.execute("REPLACE INTO reactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (key, sym, filed, label, score_, ref, d0, d1, d5, mv(d0), mv(d1), mv(d5), time.time()))
    return d5 is not None


async def run_forever() -> None:
    """Once an hour after the close: record the first-day, second-day and fifth-day move after each judged result."""
    await asyncio.sleep(300)
    while True:
        try:
            rows = await asyncio.to_thread(lambda: nse.db.execute(
                "SELECT f.key, f.symbol, f.published, s.data FROM results_filed f JOIN result_summary s ON s.key = f.key "
                "LEFT JOIN reactions r ON r.key = f.key WHERE f.symbol IS NOT NULL AND s.data IS NOT NULL "
                "AND (r.key IS NULL OR (r.move5 IS NULL AND r.updated < ?)) AND f.published > date('now', '-90 day') "
                "ORDER BY f.published DESC LIMIT 40", (time.time() - 6 * 3600,)).fetchall())
            for key, sym, filed, data in rows:
                v = (json.loads(data) or {}).get("verdict") or {}
                if not v.get("label"):
                    continue
                await yahoo.idle()
                async with yahoo._sem:
                    await asyncio.to_thread(_fill, key, sym, filed, v["label"], v.get("score"))
                nse.db.commit()
                status["reactions"] += 1
                await asyncio.sleep(1)
            status.update(last=time.time(), error=None)
        except Exception as exc:
            status["error"] = type(exc).__name__
        await asyncio.sleep(3600)


def reaction_stats() -> dict:
    keys = ("symbol", "filed", "label", "score", "move0", "move1", "move5")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM reactions ORDER BY filed DESC").fetchall()]
    by = {}
    for r in rows:
        by.setdefault(r["label"], []).append(r)
    order = ["STRONG", "ABOVE TREND", "IN LINE", "BELOW TREND", "WEAK"]
    stats = []
    for label in order:
        rs = by.get(label, [])
        for k in ("move0", "move1", "move5"):
            pass
        def agg(k):
            v = sorted(x[k] for x in rs if x[k] is not None)
            if not v:
                return None, None, 0
            return round(sum(v) / len(v), 2), round(sum(1 for x in v if x > 0) / len(v) * 100), len(v)
        a0, p0, n0 = agg("move0")
        a1, _p1, _n1 = agg("move1")
        a5, p5, n5 = agg("move5")
        stats.append({"label": label, "n": len(rs), "avg_day1": a0, "up_day1": p0, "n_day1": n0, "avg_day2": a1, "avg_day5": a5, "up_day5": p5, "n_day5": n5})
    return {"stats": stats, "items": rows[:300], **status}
