"""Monthly business updates (auto sales, NBFC disbursements, steel and cement volumes, order books, broking
metrics...): read by the local model when it has nothing more urgent, every number checked against the filing."""
import asyncio
import re
import time

from . import ai, nse, rsum

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS monthly (
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, company TEXT, month TEXT, metric TEXT, value REAL, unit TEXT,
        yoy REAL, mom REAL, quote TEXT, link TEXT, filed TEXT);
    CREATE INDEX IF NOT EXISTS monthly_sym ON monthly (symbol, month);
    CREATE TABLE IF NOT EXISTS monthly_read (link TEXT PRIMARY KEY, state TEXT, n INTEGER, ts REAL);
    """
)
nse.db.commit()

status = {"current": None, "read": 0, "last_error": None}
FIND = ("summary LIKE 'Monthly Business Update%' OR summary LIKE '%sales for the month%' OR summary LIKE '%production for the month%' "
        "OR summary LIKE '%business update for the month%' OR summary LIKE '%operational update for the month%' "
        "OR summary LIKE '%sales volume%month%' OR summary LIKE '%auto sales%' OR summary LIKE '%disbursement%month%'")
PROMPT = """Below is a listed Indian company's monthly business update. Return ONLY a JSON object:
{"month": the month it reports, like "Oct 2026",
 "metrics": [ {"name": short name of the figure, e.g. "Total vehicle sales", "Domestic sales", "Exports", "Steel sales volume",
   "Disbursements", "AUM", "Order book", "Client additions", "Average daily turnover",
   "value": number for this month, "unit": the unit as printed, e.g. "units", "tonnes", "Rs crore", "lakh", "%",
   "yoy": percent change on the same month last year if given or computable from the table, else null,
   "mom": percent change on the previous month if given, else null,
   "quote": the exact words or table row from the text that holds the number (5 to 30 words)} ] }
List at most 10 of the most important figures. Never invent numbers."""


def _todo(limit: int = 30) -> list[tuple]:
    from . import notify
    rows = nse.db.execute(f"SELECT f.link, f.symbol, f.company, f.published FROM filings f LEFT JOIN monthly_read m ON m.link = f.link "
                          f"WHERE m.link IS NULL AND f.link LIKE '%.pdf' AND f.published > date('now', '-75 day') AND ({FIND}) "
                          "ORDER BY f.published DESC LIMIT 300").fetchall()
    watch = notify._watch()
    rows.sort(key=lambda r: r[3], reverse=True)           # newest first
    rows.sort(key=lambda r: r[1] not in watch)             # your names ahead of the rest (the sort is stable)
    return rows[:limit]


async def _read(link, sym, company, filed) -> int:
    cfg = ai.settings()
    text = await rsum._text_fast(link)
    if len(text) < 200:
        raise ValueError("no text in the PDF")
    body = text[:9000]
    raw = await rsum._chat(cfg, PROMPT + "\n\nText:\n" + body)
    doc = rsum._norm(text)
    month = str(raw.get("month") or "")[:20]
    n = 0
    for m in (raw.get("metrics") or [])[:10]:
        if not isinstance(m, dict):
            continue
        try:
            value = float(str(m.get("value")).replace(",", ""))
        except (TypeError, ValueError):
            continue
        quote = str(m.get("quote") or "")
        digits = re.sub(r"\D", "", str(m.get("value")).split(".")[0])
        if len(rsum._norm(quote)) < 8 or rsum._norm(quote)[:40] not in doc or (digits and digits not in re.sub(r"\D", "", quote)):
            continue                     # the figure must be in the filing, in the quoted line
        def num(v):
            try:
                return round(float(v), 1) if v is not None else None
            except (TypeError, ValueError):
                return None
        nse.db.execute("INSERT INTO monthly (symbol, company, month, metric, value, unit, yoy, mom, quote, link, filed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (sym, company, month, str(m.get("name") or "")[:60], value, str(m.get("unit") or "")[:20], num(m.get("yoy")), num(m.get("mom")),
                        quote[:300], link, filed))
        n += 1
    return n


async def run_forever() -> None:
    await asyncio.sleep(150)
    while True:
        try:
            busy = rsum.status.get("current") or await asyncio.to_thread(rsum._queue)
            todo = await asyncio.to_thread(_todo, 1)
            if not todo or busy:
                await asyncio.sleep(60)
                continue
            link, sym, company, filed = todo[0]
            status["current"] = sym or company
            try:
                n = await _read(link, sym, company, filed)
                nse.db.execute("REPLACE INTO monthly_read VALUES (?, 'done', ?, ?)", (link, n, time.time()))
                status["read"] += 1
            except Exception as exc:
                nse.db.execute("REPLACE INTO monthly_read VALUES (?, ?, 0, ?)", (link, f"error: {type(exc).__name__}"[:60], time.time()))
                status["last_error"] = type(exc).__name__
            nse.db.commit()
            status["current"] = None
        except Exception as exc:
            status["last_error"] = type(exc).__name__
            await asyncio.sleep(60)


def latest(limit: int = 200) -> list[dict]:
    keys = ("symbol", "company", "month", "metric", "value", "unit", "yoy", "mom", "link", "filed")
    from . import notify
    watch = notify._watch()
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM monthly ORDER BY filed DESC, id LIMIT ?", (limit * 3,)).fetchall()]
    for r in rows:
        r["mine"] = r["symbol"] in watch
    rows.sort(key=lambda r: not r["mine"])
    return rows[:limit]


def company(sym: str) -> dict:
    keys = ("month", "metric", "value", "unit", "yoy", "mom", "quote", "link", "filed")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM monthly WHERE symbol = ? ORDER BY filed DESC, id", (sym.upper(),)).fetchall()]
    # one series per metric name, newest first
    series = {}
    for r in rows:
        series.setdefault(r["metric"].strip().lower(), []).append(r)
    pending = nse.db.execute(f"SELECT COUNT(*) FROM filings f LEFT JOIN monthly_read m ON m.link = f.link WHERE f.symbol = ? AND m.link IS NULL AND ({FIND})",
                             (sym.upper(),)).fetchone()[0]
    return {"symbol": sym.upper(), "items": rows, "series": [{"metric": v[0]["metric"], "points": v} for v in series.values()], "pending": pending, **status}
