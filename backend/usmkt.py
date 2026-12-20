"""The US moves that matter for Indian stocks: Indian ADRs overnight (with the price each implies for the NSE share)
and US FDA recalls by Indian drug makers (openFDA, the FDA's own public data)."""
import asyncio
import re
import time

import httpx

from . import nse, yahoo

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS fda (
        id TEXT PRIMARY KEY, firm TEXT, symbol TEXT, reported TEXT, classification TEXT, status TEXT, reason TEXT, product TEXT,
        city TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS fda_rep ON fda (reported);
    """
)
nse.db.commit()

# ADR -> (NSE symbol, NSE shares per ADR)
ADRS = {"INFY": ("INFY", 1), "WIT": ("WIPRO", 1), "HDB": ("HDFCBANK", 3), "IBN": ("ICICIBANK", 2), "RDY": ("DRREDDY", 1)}
# words in a recalling firm's name -> the listed company
FIRMS = [("sun pharma", "SUNPHARMA"), ("aurobindo", "AUROPHARMA"), ("eugia", "AUROPHARMA"), ("lupin", "LUPIN"), ("zydus", "ZYDUSLIFE"),
         ("cadila", "ZYDUSLIFE"), ("cipla", "CIPLA"), ("glenmark", "GLENMARK"), ("dr. reddy", "DRREDDY"), ("dr reddy", "DRREDDY"),
         ("alembic", "APLLTD"), ("torrent pharma", "TORNTPHARM"), ("granules", "GRANULES"), ("alkem", "ALKEM"), ("ascend lab", "ALKEM"),
         ("ipca", "IPCALAB"), ("natco", "NATCOPHARM"), ("biocon", "BIOCON"), ("strides", "STAR"), ("unichem", "UNICHEMLAB"),
         ("marksans", "MARKSANS"), ("jubilant", "JUBLPHARMA"), ("wockhardt", "WOCKPHARMA"), ("caplin", "CAPLIPOINT"), ("gland pharma", "GLAND"),
         ("piramal pharma", "PPLPHARMA"), ("divi's", "DIVISLAB"), ("divis lab", "DIVISLAB"), ("laurus", "LAURUSLABS"), ("ajanta", "AJANTPHARM"), ("shilpa medicare", "SHILPAMED"),
         ("indoco", "INDOCO"), ("emcure", "EMCURE"), ("mankind", "MANKIND"), ("lupin", "LUPIN"), ("solara", "SOLARA"), ("neuland", "NEULANDLAB"),
         ("amneal", None), ("macleods", None), ("intas", None), ("hetero", None), ("msn lab", None)]
status = {"fda_last": None, "fda_error": None, "adr_last": None}
listeners = []
_adr = {"at": 0.0, "data": {}}


def _firm_symbol(firm: str) -> str | None:
    f = (firm or "").lower()
    for words, sym in FIRMS:
        if words in f:
            return sym
    return None


def _adr_download() -> dict:
    import pandas as pd
    import yfinance as yf
    tick = list(ADRS) + [s + ".NS" for s, _ in ADRS.values()] + ["INR=X"]
    df = yf.download(tick, period="5d", interval="1d", auto_adjust=False, progress=False, threads=True, group_by="ticker")
    multi = isinstance(df.columns, pd.MultiIndex)

    def closes(t):
        c = (df[t] if multi else df)["Close"].dropna()
        return [float(x) for x in c.values], [i.strftime("%Y-%m-%d") for i in c.index]
    fx, _ = closes("INR=X")
    usdinr = fx[-1] if fx else None
    out = {}
    for adr, (sym, ratio) in ADRS.items():
        try:
            a, ad = closes(adr)
            n, nd = closes(sym + ".NS")
            if len(a) < 2 or not n or not usdinr:
                continue
            implied = a[-1] * usdinr / ratio
            prem = (implied / n[-1] - 1) * 100
            out[adr] = {"adr": adr, "symbol": sym, "ratio": ratio, "adr_close": round(a[-1], 2), "adr_date": ad[-1],
                        "adr_chg": round((a[-1] / a[-2] - 1) * 100, 2), "nse_close": round(n[-1], 2), "nse_date": nd[-1],
                        "implied_inr": round(implied, 2), "premium_pct": round(prem, 2) if abs(prem) < 25 else None, "usdinr": round(usdinr, 2)}
        except Exception:
            continue
    return out


async def adrs() -> dict:
    if time.time() - _adr["at"] > 900 or not _adr["data"]:
        try:
            await yahoo.idle()
            async with yahoo._sem:
                got = await asyncio.to_thread(_adr_download)
            if got:
                _adr.update(at=time.time(), data=got)
                status["adr_last"] = time.time()
        except Exception:
            pass
    return {"items": list(_adr["data"].values()), "at": _adr["at"]}


def _store_fda(results: list) -> list[dict]:
    new = []
    for x in results:
        rid = x.get("recall_number") or f"{x.get('recalling_firm')}|{x.get('report_date')}|{x.get('product_description', '')[:40]}"
        rep = x.get("report_date") or ""
        rep = f"{rep[:4]}-{rep[4:6]}-{rep[6:8]}" if len(rep) == 8 else rep
        sym = _firm_symbol(x.get("recalling_firm"))
        cur = nse.db.execute("INSERT OR IGNORE INTO fda VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (rid, x.get("recalling_firm"), sym, rep, x.get("classification"), x.get("status"),
                              (x.get("reason_for_recall") or "")[:300], (x.get("product_description") or "")[:200], x.get("city"), time.time()))
        if cur.rowcount and sym:
            new.append({"firm": x.get("recalling_firm"), "symbol": sym, "reported": rep, "classification": x.get("classification"),
                        "reason": x.get("reason_for_recall"), "product": (x.get("product_description") or "")[:150]})
    nse.db.commit()
    return new


async def run_forever() -> None:
    await asyncio.sleep(130)
    first = nse.db.execute("SELECT 1 FROM fda LIMIT 1").fetchone() is None
    async with httpx.AsyncClient(timeout=40) as c:
        while True:
            try:
                r = await c.get("https://api.fda.gov/drug/enforcement.json",
                                params={"search": 'country:"India"', "sort": "report_date:desc", "limit": 100})
                if r.status_code == 200:
                    new = await asyncio.to_thread(_store_fda, r.json().get("results", []))
                    if not first:
                        for ev in new:
                            for fn in listeners:
                                try:
                                    fn(ev)
                                except Exception:
                                    pass
                    first = False
                    status.update(fda_last=time.time(), fda_error=None)
                else:
                    status["fda_error"] = f"openFDA {r.status_code}"
            except Exception as exc:
                status["fda_error"] = type(exc).__name__
            await adrs()
            await asyncio.sleep(6 * 3600)


def fda_list(days: int = 365) -> list[dict]:
    keys = ("firm", "symbol", "reported", "classification", "status", "reason", "product", "city")
    return [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM fda WHERE reported >= date('now', ?) ORDER BY reported DESC LIMIT 400", (f"-{int(days)} day",)).fetchall()]
