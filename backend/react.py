"""Live prices for any NSE-listed company (not only the Nifty 500), and how far a stock has moved since
its results were filed. One batched five-minute download from Yahoo a minute covers every name in play."""
import asyncio
import time
from datetime import datetime, timedelta, timezone

from . import nse, yahoo

_bars: dict[str, dict] = {}        # symbol -> {"t": [epoch seconds], "c": [close], "at": fetched}
_wanted: dict[str, float] = {}     # symbol -> when it was last asked for
_bad: dict[str, float] = {}        # symbols Yahoo has no data for -> when we found out
status = {"last": None, "symbols": 0, "error": None}
KEEP_WANTED = 20 * 60
RETRY_BAD = 6 * 3600


INDEX_TICKERS = {
    "nifty 50": "^NSEI", "nifty bank": "^NSEBANK", "nifty it": "^CNXIT", "nifty next 50": "^NSMIDCP", "nifty 500": "^CRSLDX",
    "nifty auto": "^CNXAUTO", "nifty pharma": "^CNXPHARMA", "nifty fmcg": "^CNXFMCG", "nifty metal": "^CNXMETAL",
    "nifty realty": "^CNXREALTY", "nifty energy": "^CNXENERGY", "nifty psu bank": "^CNXPSUBANK", "nifty infrastructure": "^CNXINFRA",
    "nifty media": "^CNXMEDIA", "nifty financial services": "NIFTY_FIN_SERVICE.NS", "india vix": "^INDIAVIX", "nifty 100": "^CNX100",
    "nifty smallcap 100": "^CNXSC", "nifty private bank": "NIFTY_PVT_BANK.NS", "nifty pse": "^CNXPSE", "nifty mnc": "^CNXMNC",
    "nifty commodities": "^CNXCMDT", "nifty india consumption": "^CNXCONSUM", "nifty midcap 150": "NIFTYMIDCAP150.NS",
    "nifty smallcap 250": "NIFTYSMLCAP250.NS", "nifty healthcare index": "NIFTY_HEALTHCARE.NS", "nifty oil & gas": "NIFTY_OIL_AND_GAS.NS",
    "nifty consumer durables": "NIFTY_CONSR_DURBL.NS", "nifty cpse": "NIFTY_CPSE.NS", "nifty india defence": "NIFTY_IND_DEFENCE.NS",
    "nifty capital markets": "NIFTY_CAPITAL_MKT.NS", "nifty microcap 250": "NIFTY_MICROCAP250.NS",
}
_idx = {"at": 0.0, "data": {}}


def _index_download() -> dict:
    """Index tickers as given (not NSE equity symbols), five-minute bars."""
    import pandas as pd
    import yfinance as yf
    tickers = list(INDEX_TICKERS.values())
    df = yf.download(tickers, period="5d", interval="5m", auto_adjust=False, progress=False, threads=True, group_by="ticker")
    out = {}
    for name, tk in INDEX_TICKERS.items():
        try:
            c = (df[tk] if isinstance(df.columns, pd.MultiIndex) else df)["Close"].dropna()
            if len(c) < 2:
                continue
            last, today = float(c.iloc[-1]), c.index[-1].date()
            prev = next((float(v) for t, v in zip(reversed(c.index), reversed(c.values)) if t.date() != today), None)
            out[name] = {"last": round(last, 2), "chg": round((last / prev - 1) * 100, 2) if prev else None,
                         "as_of": int(c.index[-1].timestamp())}
        except Exception:
            continue
    return out


async def indices() -> dict:
    """Live index levels, refreshed at most once a minute. Once a reading exists a caller never waits for the refresh."""
    if not _idx["data"]:
        await _refresh_indices()
    elif time.time() - _idx["at"] > 55 and not _idx.get("busy"):
        _idx["busy"] = True
        asyncio.create_task(_refresh_indices())
    return {"indices": _idx["data"], "at": _idx["at"], "market_open": yahoo.market_open()}


async def _refresh_indices() -> None:
    try:
        await yahoo.idle()
        async with yahoo._sem:
            got = await asyncio.to_thread(_index_download)
        if got:
            _idx.update(at=time.time(), data=got)
    except Exception:
        pass
    finally:
        _idx["busy"] = False


def want(symbol: str) -> None:
    """Ask for this symbol's price to be kept fresh for the next twenty minutes."""
    if symbol and time.time() - _bad.get(symbol, 0) > RETRY_BAD:
        _wanted[symbol] = time.time()


def _download(symbols: list[str]) -> dict:
    import pandas as pd
    import yfinance as yf
    tickers = [yahoo.to_y(s) for s in symbols]
    df = yf.download(tickers, period="5d", interval="5m", auto_adjust=False, progress=False, threads=True, group_by="ticker")
    out, multi = {}, isinstance(df.columns, pd.MultiIndex)
    for sym, tk in zip(symbols, tickers):
        try:
            c = (df[tk] if multi else df)["Close"].dropna()
            if len(c) < 2:
                continue
            out[sym] = {"t": [int(x.timestamp()) for x in c.index], "c": [round(float(v), 2) for v in c.values], "at": time.time()}
        except Exception:
            continue
    return out


def _day(ts: int) -> str:
    return (datetime.fromtimestamp(ts, timezone.utc) + timedelta(seconds=yahoo.IST_OFFSET)).strftime("%Y-%m-%d")


def quote(symbol: str) -> dict | None:
    """Last price and the day's change: Groww's live price when connected, else Yahoo's five-minute bars."""
    from . import groww
    live = groww.ltp(symbol)
    b = _bars.get(symbol)
    if not b:
        return {"last": live, "chg": None, "as_of": int(time.time()), "src": "Groww"} if live else None
    last, today = b["c"][-1], _day(b["t"][-1])
    prev = next((c for t, c in zip(reversed(b["t"]), reversed(b["c"])) if _day(t) != today), None)
    if live:
        last = live
        if _day(int(time.time())) != today:          # Yahoo has no bar today yet: yesterday's last bar is the previous close
            prev = b["c"][-1]
    return {"last": last, "chg": round((last / prev - 1) * 100, 2) if prev else None, "as_of": int(time.time()) if live else b["t"][-1],
            "src": "Groww" if live else "Yahoo"}


def reaction(symbol: str, published: str) -> dict | None:
    """The move since the filing: the last traded price at or before it was filed, against the price now."""
    b = _bars.get(symbol)
    if not b or not published:
        return None
    try:
        filed = time.mktime(time.strptime(published, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None
    ref = None
    for t, c in zip(b["t"], b["c"]):
        if t + 300 <= filed + 60:            # a bar that had closed by the time of the filing
            ref = c
        else:
            break
    q = quote(symbol) or {}
    out = {"last": q.get("last"), "day": q.get("chg"), "ref": ref, "since": None, "traded": False}
    if ref and (b["t"][-1] > filed or (q.get("src") == "Groww" and time.time() > filed + 300)):     # it has traded since the filing
        out["since"] = round((q.get("last") or b["c"][-1]) / ref * 100 - 100, 2)
        out["traded"] = True
        after = [c for t, c in zip(b["t"], b["c"]) if t > filed]
        if after:
            out["high_since"] = round((max(after) / ref - 1) * 100, 2)
            out["low_since"] = round((min(after) / ref - 1) * 100, 2)
    return out


def in_play() -> list[str]:
    """Names worth a live price: results in the last 36 hours, anything looked up recently, your watchlist and holdings."""
    syms = set(_in_play())
    try:
        syms |= {r[0] for r in nse.db.execute("SELECT symbol FROM watchlist").fetchall()}
        syms |= {r[0] for r in nse.db.execute("SELECT symbol FROM holdings").fetchall()}
    except Exception:
        pass
    return sorted(syms)


def _in_play() -> list[str]:
    since = time.time() - 36 * 3600
    syms = {r[0] for r in nse.db.execute("SELECT DISTINCT symbol FROM results_filed WHERE seen > ? AND symbol IS NOT NULL", (since,)).fetchall()}
    now = time.time()
    for s, at in list(_wanted.items()):
        if now - at > KEEP_WANTED:
            _wanted.pop(s, None)
    syms |= set(_wanted)
    return sorted(s for s in syms if now - _bad.get(s, 0) > RETRY_BAD)


async def run_forever() -> None:
    await asyncio.sleep(30)
    while True:
        wait = 60 if yahoo.market_open() else 600
        try:
            syms = await asyncio.to_thread(_in_play)
            # names asked for in the search bar a moment ago go first, and do not wait for the market
            fresh = [s for s in syms if s not in _bars]
            stale = [s for s in syms if s in _bars and time.time() - _bars[s]["at"] > wait - 5]
            todo = fresh + stale
            for i in range(0, len(todo), 60):
                chunk = todo[i:i + 60]
                await yahoo.idle()
                async with yahoo._sem:
                    got = await asyncio.to_thread(_download, chunk)
                _bars.update(got)
                if got:
                    status["ok_at"] = time.time()
                for s in chunk:
                    if s not in got and s not in _bars:
                        _bad[s] = time.time()
                await asyncio.sleep(1)
            status.update(last=time.time(), symbols=len(_bars), error=None if todo == [] or status.get("ok_at", 0) > time.time() - wait * 3 else "Yahoo returned no prices")
        except Exception as exc:
            status["error"] = type(exc).__name__
        # wake early if the search bar asked for a name we have no price for
        for _ in range(int(wait / 3)):
            await asyncio.sleep(3)
            if any(s not in _bars and time.time() - _bad.get(s, 0) > RETRY_BAD for s in _wanted):
                break
