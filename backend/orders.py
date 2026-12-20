"""Order wins: every "bagging / receiving of orders" filing opened and read for the order's value, then set against
the company's annual revenue, so a large order for a small company stands out at once. No model: the amount is
taken from the sentence that names the order."""
import asyncio
import time

from . import nse, results, rsum
from .orderparse import USDINR
from . import orderparse

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS orders (
        link TEXT PRIMARY KEY, symbol TEXT, company TEXT, filed TEXT, value_cr REAL, note TEXT, ttm_rev_cr REAL, ratio REAL,
        snippet TEXT, state TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS orders_filed ON orders (filed);
    """
)
nse.db.commit()
try:
    nse.db.execute("ALTER TABLE orders ADD COLUMN kind TEXT")
    nse.db.commit()
except Exception:
    pass                                            # already there

status = {"read": 0, "last": None, "error": None}
FIND_MOU = ("(lower(summary) LIKE '%memorandum of understanding%' OR summary LIKE '%MoU%' OR summary LIKE '%MOU %' "
            "OR summary LIKE '%MOU.%' OR summary LIKE '%MOU,%' OR lower(summary) LIKE '%strategic partnership agreement%')")
listeners = []
FIND = ("(lower(summary) LIKE 'bagging/receiving of orders%' OR lower(summary) LIKE '%bagging of order%' OR lower(summary) LIKE '%receipt of order%' "
        "OR lower(summary) LIKE '%letter of award%' OR lower(summary) LIKE '%award of contract%' OR lower(summary) LIKE '%order win%' "
        "OR lower(summary) LIKE '%receives order%' OR lower(summary) LIKE '%received an order%' OR lower(summary) LIKE '%secures order%' "
        "OR lower(summary) LIKE '%bags order%' OR lower(summary) LIKE '%work order%')")
def usdinr() -> float:
    from . import usmkt
    rates = [x.get("usdinr") for x in usmkt._adr["data"].values() if x.get("usdinr")]
    return rates[0] if rates else USDINR


def _to_cr(num: str, unit: str | None, usd: bool) -> float | None:
    return orderparse.to_cr(num, unit, usd, usdinr() if usd else USDINR)


def order_value(text: str) -> tuple[float | None, str, str]:
    """(value in crore, note, the words it came from). The largest amount that sits in a sentence about the order."""
    return orderparse.order_value(text, usdinr())


def _ttm_revenue(sym: str | None) -> float | None:
    if not sym:
        return None
    _b, rows = results._rows(sym, None)
    if not rows or len(rows) < 4:
        return None
    vals = [r.get("revenue") for r in rows[-4:]]
    return round(sum(vals), 1) if None not in vals else None


def _todo(limit=8) -> list[tuple]:
    rows = nse.db.execute(f"SELECT f.link, f.symbol, f.company, f.published, f.summary FROM filings f LEFT JOIN orders o ON o.link = f.link "
                          f"WHERE o.link IS NULL AND f.link LIKE '%.pdf' AND f.published > date('now', '-60 day') AND ({FIND} OR {FIND_MOU}) "
                          "ORDER BY f.published DESC LIMIT ?", (limit * 3,)).fetchall()
    out = []
    for link, sym, company, filed, summary in rows:
        kind = orderparse.kind_of(summary)
        if kind:
            out.append((link, sym, company, filed, summary, kind))
    return out[:limit]




async def run_forever() -> None:
    from . import redflags
    await asyncio.sleep(100)
    while True:
        try:
            todo = await asyncio.to_thread(_todo)
            for link, sym, company, filed, summary, kind in todo:
                sym = sym or redflags._symbol(company)
                try:
                    text = await rsum._text_fast(link)
                except Exception:
                    text = ""
                val, note, snip = order_value(summary + " " + text[:20000])
                if sym:
                    try:
                        await asyncio.wait_for(results.ensure_history(sym), 15)
                    except Exception:
                        pass
                rev = await asyncio.to_thread(_ttm_revenue, sym)
                ratio = round(val / rev * 100, 1) if val and rev else None
                await asyncio.to_thread(nse.db.execute, "INSERT OR REPLACE INTO orders (link, symbol, company, filed, value_cr, note, ttm_rev_cr, ratio, "
                                        "snippet, state, seen, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                        (link, sym, company, filed, val, note, rev, ratio, snip[:300], "read" if val else "value not stated", time.time(), kind))
                await asyncio.to_thread(nse.db.commit)
                status["read"] += 1
                if filed >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 1 * 86400)):      # fresh filings only, never the backlog
                    head = orderparse.headline(summary)
                    ev = {"kind": kind, "symbol": sym, "company": company, "filed": filed, "value_cr": val, "ttm_rev_cr": rev, "ratio": ratio,
                          "link": link, "note": note, "snippet": snip, "summary": head[:250]}
                    for fn in listeners:
                        try:
                            fn(ev)
                        except Exception:
                            pass
                await asyncio.sleep(1)
            status.update(last=time.time(), error=None)
            await asyncio.sleep(5 if todo else 60)
        except Exception as exc:
            status["error"] = type(exc).__name__
            await asyncio.sleep(60)


def market(days: int = 60) -> dict:
    from . import notify
    watch = notify._watch()
    keys = ("symbol", "company", "filed", "value_cr", "note", "ttm_rev_cr", "ratio", "snippet", "link", "state", "kind")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM orders WHERE filed >= date('now', ?) ORDER BY filed DESC",
                                                       (f"-{int(days)} day",)).fetchall()]
    for r in rows:
        r["mine"] = r["symbol"] in watch
    return {"items": rows, **status}


def company(sym: str) -> list[dict]:
    keys = ("symbol", "company", "filed", "value_cr", "note", "ttm_rev_cr", "ratio", "snippet", "link", "state", "kind")
    return [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM orders WHERE symbol = ? ORDER BY filed DESC", (sym.upper(),)).fetchall()]
