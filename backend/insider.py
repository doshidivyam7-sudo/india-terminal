"""Insider trades: promoters, directors and key staff buying, selling or pledging, from NSE's insider-trading
(SEBI PIT) disclosures. Read company by company: your names every hour, the Nifty 500 every six hours."""
import asyncio
import time
from datetime import datetime

import httpx

from . import nse

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS insider (
        id TEXT PRIMARY KEY, symbol TEXT, company TEXT, person TEXT, category TEXT, side TEXT, mode TEXT, sec_type TEXT,
        qty REAL, value REAL, before_pct REAL, after_pct REAL, traded_from TEXT, traded_to TEXT, disclosed TEXT, xbrl TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS insider_sym ON insider (symbol, disclosed);
    CREATE INDEX IF NOT EXISTS insider_disc ON insider (disclosed);
    """
)
nse.db.commit()

status = {"last": None, "error": None, "symbols_read": 0, "new": 0}
listeners = []
BIG_BUY_CR = 5          # promoter market purchases this large are worth a message for any company


def _f(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _iso(text: str | None) -> str | None:
    for fmt in ("%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            return datetime.strptime((text or "").strip(), fmt).strftime("%Y-%m-%d %H:%M:%S" if "H" in fmt else "%Y-%m-%d")
        except ValueError:
            continue
    return None


def _store(rows: list, first_time: bool) -> list[dict]:
    events = []
    for x in rows:
        rid = f"{x.get('did')}|{x.get('pid')}|{x.get('acqName')}|{x.get('secAcq')}"
        side = (x.get("tdpTransactionType") or x.get("acqMode") or "").strip()
        rec = (rid, (x.get("symbol") or "").strip(), x.get("company"), (x.get("acqName") or "").strip(), x.get("personCategory"),
               side, x.get("acqMode"), x.get("secType"), _f(x.get("secAcq")), _f(x.get("secVal")), _f(x.get("befAcqSharesPer")),
               _f(x.get("afterAcqSharesPer")), x.get("acqfromDt"), x.get("acqtoDt"), _iso(x.get("date")), x.get("xbrl"), time.time())
        cur = nse.db.execute("INSERT OR IGNORE INTO insider VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rec)
        if cur.rowcount:
            status["new"] += 1
            disclosed = rec[14] or ""
            if not first_time and disclosed >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 5 * 86400)):
                events.append(dict(zip(("id", "symbol", "company", "person", "category", "side", "mode", "sec_type", "qty", "value",
                                        "before_pct", "after_pct", "traded_from", "traded_to", "disclosed"), rec[:15])))
    nse.db.commit()
    return events


async def run_forever() -> None:
    from . import holdings, notify, universe
    await asyncio.sleep(90)
    async with httpx.AsyncClient(headers=holdings.HEADERS, timeout=40, follow_redirects=True) as c:
        warmed = 0.0
        while True:
            try:
                if time.time() - warmed > 1800:
                    await c.get("https://www.nseindia.com/companies-listing/corporate-filings-insider-trading")
                    warmed = time.time()
                watch = notify._watch()
                order = sorted(watch) + [s for s in universe.members if s not in watch]
                due = [s for s in order if nse.cache_get("pit:" + s, 3600 if s in watch else 6 * 3600) is None][:6]
                for sym in due:
                    first = nse.cache_get("pit:seen:" + sym, 3650 * 86400) is None
                    r = await c.get("https://www.nseindia.com/api/corporates-pit", params={"index": "equities", "symbol": sym})
                    if r.status_code in (401, 403, 429):
                        raise PermissionError(f"NSE answered {r.status_code}")
                    d = r.json() if r.status_code == 200 else {}
                    rows = d.get("data", []) if isinstance(d, dict) else []
                    for ev in await asyncio.to_thread(_store, rows, first):
                        for fn in listeners:
                            try:
                                fn(ev)
                            except Exception:
                                pass
                    nse.cache_put("pit:" + sym, 1)
                    nse.cache_put("pit:seen:" + sym, 1)
                    status["symbols_read"] += 1
                    await asyncio.sleep(2)
                status.update(last=time.time(), error=None)
                await asyncio.sleep(5 if due else 300)
            except PermissionError as exc:
                status["error"] = f"{exc}; pausing 20 minutes"
                await asyncio.sleep(1200)
            except Exception as exc:
                status["error"] = type(exc).__name__
                await asyncio.sleep(60)


KEYS = ("symbol", "company", "person", "category", "side", "mode", "sec_type", "qty", "value", "before_pct", "after_pct",
        "traded_from", "traded_to", "disclosed", "xbrl")


def _rows(sql: str, args=()) -> list[dict]:
    out = [dict(zip(KEYS, r)) for r in nse.db.execute(sql, args).fetchall()]
    for r in out:
        r["value_cr"] = round(r["value"] / 1e7, 2) if r.get("value") else None
        s = (r.get("side") or "").lower()
        r["dir"] = "BUY" if "buy" in s or "purchase" in s or "acqui" in s else "SELL" if "sell" in s or "sale" in s or "dispos" in s else (
            "PLEDGE" if "pledge" in s or "invoc" in s or "revoc" in s or "creat" in s else s.upper()[:12])
    return out


def company(sym: str) -> list[dict]:
    return _rows(f"SELECT {', '.join(KEYS)} FROM insider WHERE symbol = ? ORDER BY disclosed DESC LIMIT 200", (sym.upper(),))


def market(days: int = 30) -> dict:
    from . import notify
    watch = notify._watch()
    rows = _rows(f"SELECT {', '.join(KEYS)} FROM insider WHERE disclosed >= date('now', ?) ORDER BY disclosed DESC LIMIT 1500", (f"-{int(days)} day",))
    for r in rows:
        r["mine"] = r["symbol"] in watch
    # net promoter and director buying by company, biggest first
    net = {}
    for r in rows:
        if r["dir"] not in ("BUY", "SELL") or not r["value_cr"]:
            continue
        if not any(k in (r.get("category") or "").lower() for k in ("promoter", "director", "kmp", "key managerial", "immediate relative")):
            continue
        n = net.setdefault(r["symbol"], {"symbol": r["symbol"], "company": r["company"], "bought_cr": 0.0, "sold_cr": 0.0, "trades": 0, "mine": r["mine"]})
        n["bought_cr" if r["dir"] == "BUY" else "sold_cr"] += r["value_cr"]
        n["trades"] += 1
    for n in net.values():
        n["net_cr"] = round(n["bought_cr"] - n["sold_cr"], 2)
        n["bought_cr"], n["sold_cr"] = round(n["bought_cr"], 2), round(n["sold_cr"], 2)
    return {"items": rows[:600], "net": sorted(net.values(), key=lambda n: (not n["mine"], -abs(n["net_cr"])))[:150], **status}
