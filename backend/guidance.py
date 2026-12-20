"""Guidance tracker: what management said it would deliver, and whether it did.

Each concall transcript is read once by the local model, which lists every forward-looking number (revenue growth,
margins, profit growth, volumes, capex, order inflow, order book) with the period it is for and the exact words.
A promise is kept only if its words are really in the transcript. When the period is over and the figures are on
file (NSE's own results), it is scored: met, missed, or close. Each company builds a credibility record from that."""
import asyncio
import json
import re
import time

from . import ai, nse, results, rsum

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS guidance (
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, call_date TEXT, link TEXT, metric TEXT, low REAL, high REAL,
        unit TEXT, period TEXT, basis TEXT, quote TEXT, added REAL);
    CREATE INDEX IF NOT EXISTS guidance_sym ON guidance (symbol);
    CREATE TABLE IF NOT EXISTS guidance_read (link TEXT PRIMARY KEY, state TEXT, n INTEGER, ts REAL);
    """
)
nse.db.commit()

status = {"current": None, "read": 0, "last_error": None}
METRICS = {"revenue_growth": "Revenue growth", "ebitda_margin": "EBITDA margin", "pat_growth": "Profit growth",
           "volume_growth": "Volume growth", "capex": "Capex", "order_inflow": "Order inflow", "order_book": "Order book",
           "loan_growth": "Loan / AUM growth", "nim": "Net interest margin", "credit_cost": "Credit cost", "other": "Other"}
QUERY = ("guidance expect expecting target targeting outlook grow growth double digit percent margin ebitda revenue topline "
         "volume capex order inflow order book pipeline fy27 fy28 next year coming quarters sustain aim aspire plan")
PROMPT = """Below are passages from an Indian listed company's earnings call transcript (call held on {date}).
List every specific forward-looking target or guidance that management gives with a NUMBER. Return ONLY a JSON object:
{{"guidance": [ {{"metric": one of "revenue_growth", "ebitda_margin", "pat_growth", "volume_growth", "capex", "order_inflow",
"order_book", "loan_growth", "nim", "credit_cost", "other",
 "low": number, "high": number (same as low if a single figure),
 "unit": "%" for growth or margin percentages, "cr" for rupee crore amounts, "bps" for basis points,
 "period": the period it is for, written like "FY27", "Q3 FY27", "H2 FY27", "FY28", or "next 2-3 years",
 "basis": "consolidated" or "standalone" or "segment: <name>" if it is for one segment only,
 "quote": the exact words from the passages (10 to 35 words) where management says it}} ]}}
Rules: only management's own guidance, never an analyst's question or estimate. Indian fiscal years run April to March:
FY27 means April 2026 to March 2027. If no numeric guidance is given, return {{"guidance": []}}. Never invent numbers."""

FY = re.compile(r"\bFY\s?'?(\d{2,4})\b", re.I)


def _fy_end(period: str) -> tuple[str | None, str | None]:
    """'FY27' -> ('2027-03-31', 'FY'); 'Q3 FY27' -> ('2026-12-31', 'Q'); 'H2 FY27' -> ('2027-03-31', 'H')."""
    p = (period or "").upper().replace(" ", "")
    m = FY.search(period or "")
    if not m:
        return None, None
    y = int(m.group(1))
    y = y + 2000 if y < 100 else y
    q = re.search(r"Q([1-4])", p)
    h = re.search(r"H([12])", p)
    if q:
        n = int(q.group(1))
        return {1: f"{y - 1}-06-30", 2: f"{y - 1}-09-30", 3: f"{y - 1}-12-31", 4: f"{y}-03-31"}[n], "Q"
    if h:
        return (f"{y - 1}-09-30" if h.group(1) == "1" else f"{y}-03-31"), "H"
    return f"{y}-03-31", "FY"


def _number_in(quote: str, *vals) -> bool:
    nums = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", quote.replace(",", ""))}
    return any(v is not None and any(abs(v - n) < 0.01 for n in nums) for v in vals)




async def _extract(link: str, sym: str, call_date: str) -> int:
    cfg = ai.settings()
    _title, text, _pages = await ai._document("cc:" + link)
    passages, _ = await asyncio.to_thread(ai.select, text, QUERY, 11000)    # background job: reads more, accuracy over speed
    raw = await rsum._chat(cfg, PROMPT.format(date=call_date[:10]) + "\n\nPassages:\n" + passages)
    doc = rsum._norm(text)
    n = 0
    for g in (raw.get("guidance") or [])[:25]:
        if not isinstance(g, dict):
            continue
        quote = str(g.get("quote") or "").strip()
        metric = g.get("metric") if g.get("metric") in METRICS else "other"
        try:
            low = float(g.get("low")) if g.get("low") is not None else None
            high = float(g.get("high")) if g.get("high") is not None else low
        except (TypeError, ValueError):
            continue
        if low is None or not rsum._quoted(quote, doc) or not _number_in(quote, low, high):
            continue                      # not in the transcript, or the number is not in the quote: drop it
        if low > high:
            low, high = high, low
        end, _kind = _fy_end(str(g.get("period") or ""))
        if end and end <= call_date[:10]:
            continue                      # a period already over when the call was held: that is a result, not guidance
        if metric == "other":             # the model often files a clear metric under "other"
            q = quote.lower()
            for m, words in (("loan_growth", r"credit growth|loan growth|advances|aum|loan book|disbursement"),
                             ("revenue_growth", r"revenue|top ?line|sales growth"), ("ebitda_margin", r"ebitda margin|operating margin"),
                             ("pat_growth", r"profit growth|pat growth|bottom ?line"), ("nim", r"\bnim\b|net interest margin"),
                             ("credit_cost", r"credit cost|slippage"), ("capex", r"capex|capital expenditure"),
                             ("order_inflow", r"order inflow"), ("order_book", r"order book"), ("volume_growth", r"volume")):
                if re.search(words, q):
                    metric = m
                    break
        nse.db.execute("INSERT INTO guidance (symbol, call_date, link, metric, low, high, unit, period, basis, quote, added) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (sym, call_date, link, metric, low, high, str(g.get("unit") or "")[:6], str(g.get("period") or "")[:30],
                        str(g.get("basis") or "")[:60], quote[:400], time.time()))
        n += 1
    return n


def _todo() -> list[tuple]:
    return nse.db.execute("SELECT t.link, t.symbol, t.published FROM transcripts t LEFT JOIN guidance_read g ON g.link = t.link "
                          "WHERE g.link IS NULL AND length(t.text) > 5000 ORDER BY t.published DESC").fetchall()


async def run_forever() -> None:
    """Reads transcripts only while the model has no results to read: results come first in results season."""
    await asyncio.sleep(120)
    while True:
        try:
            # official quarterly figures for every company with guidance, so it can be scored
            for (s,) in nse.db.execute("SELECT DISTINCT symbol FROM guidance").fetchall():
                if nse.cache_get("guid:hist:" + s, 86400) is None:
                    try:
                        await asyncio.wait_for(results.ensure_history(s), 60)
                    except Exception:
                        pass
                    nse.cache_put("guid:hist:" + s, 1)
            todo = await asyncio.to_thread(_todo)
            busy = rsum.status.get("current") or await asyncio.to_thread(rsum._queue)
            if not todo or busy:
                await asyncio.sleep(60)
                continue
            st = await ai.status()
            if not (st["reachable"] and st["model_present"]):
                await asyncio.sleep(120)
                continue
            link, sym, published = todo[0]
            status["current"] = sym
            try:
                n = await _extract(link, sym, published)
                nse.db.execute("REPLACE INTO guidance_read VALUES (?, 'done', ?, ?)", (link, n, time.time()))
                status["read"] += 1
                status["last_error"] = None
            except Exception as exc:
                nse.db.execute("REPLACE INTO guidance_read VALUES (?, ?, 0, ?)", (link, f"error: {type(exc).__name__}"[:60], time.time()))
                status["last_error"] = type(exc).__name__
            nse.db.commit()
            status["current"] = None
        except Exception as exc:
            status["last_error"] = type(exc).__name__
            await asyncio.sleep(60)


# ---------------------------------------------------------------- scoring against what was delivered
def _actual(sym: str, metric: str, period: str, basis_hint: str) -> dict:
    """The delivered figure for a metric and period, from NSE's filed results."""
    end, kind = _fy_end(period)
    if not end or metric not in ("revenue_growth", "ebitda_margin", "pat_growth"):
        return {"state": "not scorable"}
    basis = "Standalone" if "standalone" in (basis_hint or "").lower() else None
    _b, rows = results._rows(sym, basis)
    by_qe = {r["qe"]: r for r in rows or []}
    if not rows:
        return {"state": "no results on file"}
    if kind == "Q":
        r = by_qe.get(end)
        if not r:
            return {"state": "pending" if end > rows[-1]["qe"] else "no results on file", "ends": end}
        val = {"revenue_growth": r.get("revenue_yoy"), "ebitda_margin": r.get("ebitda_m"), "pat_growth": r.get("pat_yoy")}[metric]
        return {"state": "known", "value": val, "ends": end, "of": f"quarter to {end}"}
    # a full year or half year: add up its quarters
    y, mo = int(end[:4]), int(end[5:7])
    qs = [f"{y - 1}-06-30", f"{y - 1}-09-30", f"{y - 1}-12-31", f"{y}-03-31"] if kind == "FY" else (
        [f"{y}-06-30", f"{y}-09-30"] if mo == 9 else [f"{y - 1}-12-31", f"{y}-03-31"])
    prev = [f"{int(q[:4]) - 1}{q[4:]}" for q in qs]
    have = [by_qe.get(q) for q in qs]
    if any(h is None for h in have):
        done = [h for h in have if h]
        return {"state": "pending" if qs[-1] > rows[-1]["qe"] else "no results on file", "ends": end,
                "so_far": len(done), "of_quarters": len(qs)}
    old = [by_qe.get(q) for q in prev]

    def tot(rs, k):
        v = [r.get(k) for r in rs if r]
        return sum(v) if len(v) == len(rs) and None not in v else None
    if metric == "ebitda_margin":
        rev, eb = tot(have, "revenue"), tot(have, "ebitda")
        val = eb / rev * 100 if rev and eb is not None else None
    else:
        k = "revenue" if metric == "revenue_growth" else "pat"
        now, before = tot(have, k), tot(old, k)
        val = (now / before - 1) * 100 if now is not None and before not in (None, 0) else None
    if val is None:
        return {"state": "no results on file", "ends": end}
    return {"state": "known", "value": round(val, 1), "ends": end, "of": period.upper()}


def score(g: dict) -> dict:
    a = _actual(g["symbol"], g["metric"], g["period"], g.get("basis") or "")
    out = {**g, "actual": a.get("value"), "state": a["state"], "of": a.get("of")}
    if a["state"] != "known" or a.get("value") is None or g.get("unit") not in ("%", ""):
        out["verdict"] = a["state"]
        return out
    v, low = a["value"], g["low"]
    tol = 0.5 if g["metric"] == "ebitda_margin" else 1.0
    out["verdict"] = "met" if v >= low - tol else "close" if v >= low - 3 * tol else "missed"
    out["gap"] = round(v - low, 1)
    return out


def company(sym: str) -> dict:
    keys = ("id", "symbol", "call_date", "link", "metric", "low", "high", "unit", "period", "basis", "quote")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM guidance WHERE symbol = ? ORDER BY call_date DESC, id", (sym.upper(),)).fetchall()]
    scored = [score(r) for r in rows]
    for r in scored:
        r["metric_label"] = METRICS.get(r["metric"], r["metric"])
    final = [r for r in scored if r["verdict"] in ("met", "missed", "close")]
    rec = {"met": sum(r["verdict"] == "met" for r in final), "close": sum(r["verdict"] == "close" for r in final),
           "missed": sum(r["verdict"] == "missed" for r in final)}
    rec["scored"] = len(final)
    rec["credibility"] = round((rec["met"] + 0.5 * rec["close"]) / rec["scored"] * 100) if rec["scored"] else None
    calls = nse.db.execute("SELECT COUNT(*), SUM(g.state = 'done') FROM transcripts t LEFT JOIN guidance_read g ON g.link = t.link WHERE t.symbol = ?",
                           (sym.upper(),)).fetchone()
    return {"symbol": sym.upper(), "items": scored, "record": rec, "calls": calls[0], "calls_read": calls[1] or 0, **status}


def overview() -> list[dict]:
    syms = [r[0] for r in nse.db.execute("SELECT DISTINCT symbol FROM transcripts").fetchall()]
    out = []
    for s in syms:
        c = company(s)
        out.append({"symbol": s, "guidance": len(c["items"]), "calls": c["calls"], "calls_read": c["calls_read"], **c["record"],
                    "latest": next(({"metric": i["metric_label"], "low": i["low"], "high": i["high"], "unit": i["unit"], "period": i["period"]}
                                    for i in c["items"]), None)})
    out.sort(key=lambda r: (r["credibility"] is None, -(r["credibility"] or 0)))
    return out
