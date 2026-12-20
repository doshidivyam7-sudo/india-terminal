"""Order wins: every "bagging / receiving of orders" filing opened and read for the order's value, then set against
the company's annual revenue, so a large order for a small company stands out at once. No model: the amount is
taken from the sentence that names the order."""
import asyncio
import re
import time

from . import nse, results, rsum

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
MOU_WORD = re.compile(r"memorandum of understanding|\bmou\b|strategic partnership agreement", re.I)
listeners = []
FIND = ("(lower(summary) LIKE 'bagging/receiving of orders%' OR lower(summary) LIKE '%bagging of order%' OR lower(summary) LIKE '%receipt of order%' "
        "OR lower(summary) LIKE '%letter of award%' OR lower(summary) LIKE '%award of contract%' OR lower(summary) LIKE '%order win%' "
        "OR lower(summary) LIKE '%receives order%' OR lower(summary) LIKE '%received an order%' OR lower(summary) LIKE '%secures order%' "
        "OR lower(summary) LIKE '%bags order%' OR lower(summary) LIKE '%work order%')")
AMOUNT = re.compile(r"(?:(?:rs\.?|inr|₹|rupees)\s*([\d,]+(?:\.\d+)?)\s*(crores?|cr\.?|lakhs?|lacs?|million|mn|billion|bn)?"
                    r"|(?:usd|us\$|\$)\s*([\d,]+(?:\.\d+)?)\s*(million|mn|billion|bn|thousand|k)?"
                    r"|([\d,]+(?:\.\d+)?)\s*(crores?|cr\.?)\b)", re.I)
NEAR = re.compile(r"order|contract|award|loa|letter of intent|worth|valu|consideration|work|purchase|supply|project", re.I)
NOT_ORDER = re.compile(r"turnover|revenue|net worth|paid[- ]up|share capital|market cap|profit|last year|previous year|total income|"
                       r"cumulative|order ?book|outstanding orders?|orders? (in hand|on hand|position)|unexecuted|total orders?|year ended|fy ?\d{2}|proceeds|issue price|offer price|\bipo\b|working capital|face value|"
                       r"premium of|per (equity )?share|preferential|warrant", re.I)
BOOK = re.compile(r"order ?book|outstanding orders?|orders? (in hand|on hand|position)|unexecuted orders?|total orders?|confirmed orders?|pending orders?", re.I)
USDINR = 93.0                                   # fallback only; the live rate is used when known


def usdinr() -> float:
    from . import usmkt
    rates = [x.get("usdinr") for x in usmkt._adr["data"].values() if x.get("usdinr")]
    return rates[0] if rates else USDINR


def _to_cr(num: str, unit: str | None, usd: bool) -> float | None:
    if re.fullmatch(r"\d+(,\d+)*,\d{1,2}", num):      # "386,87" is a decimal comma: no grouping ends in two digits
        head, _, tail = num.rpartition(",")
        num = head.replace(",", "") + "." + tail
    try:
        v = float(num.replace(",", ""))
    except ValueError:
        return None
    u = (unit or "").lower()
    if usd:
        mult = 1e6 if u.startswith(("million", "mn")) else 1e9 if u.startswith(("billion", "bn")) else 1e3 if u.startswith(("thousand", "k")) else 1
        return v * mult * usdinr() / 1e7
    if u.startswith(("crore", "cr")):
        return v
    if u.startswith(("lakh", "lac")):
        return v / 100
    if u.startswith(("million", "mn")):
        return v / 10
    if u.startswith(("billion", "bn")):
        return v * 100
    return v / 1e7 if v >= 1e5 else None          # a bare rupee figure


def order_value(text: str) -> tuple[float | None, str, str]:
    """(value in crore, note, the words it came from). The largest amount that sits in a sentence about the order."""
    best, snip, note = None, "", ""
    t = re.sub(r"\s+", " ", text)
    for m in AMOUNT.finditer(t):
        before = t[max(0, m.start() - 160): m.start()]
        after = t[m.end(): m.end() + 60]
        if not NEAR.search(before + after) or NOT_ORDER.search(before[-70:] + after[:30]):
            continue
        if BOOK.search(re.split(r"(?<=[a-z0-9])\.\s", before)[-1]):      # the order book, said earlier in the same sentence
            continue
        if m.group(1):
            v = _to_cr(m.group(1), m.group(2), False)
        elif m.group(3):
            v = _to_cr(m.group(3), m.group(4), True)
        else:
            v = _to_cr(m.group(5), m.group(6), False)
        if v is None or v <= 0.05 or v > 2_00_000:
            continue
        if best is None or v > best:
            best, snip = v, t[max(0, m.start() - 120): m.end() + 40].strip()
            note = f"US dollar amount converted at Rs {usdinr():.1f}" if m.group(3) else ""
    return (round(best, 2) if best else None), note, snip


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
        is_mou = bool(MOU_WORD.search(summary or "")) and not re.search(r"bagging|receiving of orders|letter of award|work order", summary or "", re.I)
        if is_mou or re.search(FIND_RX, summary or ""):
            out.append((link, sym, company, filed, summary, "MOU" if is_mou else "ORDER"))
    return out[:limit]


FIND_RX = re.compile(r"bagging|receiving of orders|receipt of order|letter of award|award of contract|order win|receives? (an )?order|"
                     r"secures? order|bags? order|work order", re.I)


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
                    head = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", re.sub(r"^BSE \d+ \| ", "", summary or ""), flags=re.I)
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
