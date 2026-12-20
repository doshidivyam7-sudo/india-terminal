"""Yahoo Finance access (via yfinance): prices, history, fundamentals.

Yahoo is free and unofficial. It is the only keyless source with long adjusted
history, delayed quotes and statements for NSE stocks, so the terminal uses it
and labels it. Everything Yahoo-specific lives here so a licensed feed can
replace it later.
"""
import asyncio
import logging
import math
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

from . import nse

logging.getLogger("yfinance").setLevel(logging.CRITICAL)
CRORE = 1e7
IST_OFFSET = 19800


class YahooError(Exception):
    pass


def to_y(symbol: str) -> str:
    """NSE symbol -> Yahoo ticker. Indices (^NSEI), FX and futures pass through."""
    return symbol if symbol.startswith("^") or "=" in symbol else symbol + ".NS"


def _f(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


_sem = asyncio.Semaphore(3)   # a few Yahoo calls at once; more than that fails intermittently
_interactive = 0              # requests a person is waiting on, in flight or queued


async def idle(max_wait: float = 30) -> None:
    """Let background jobs wait until no interactive request needs Yahoo."""
    waited = 0.0
    while _interactive > 0 and waited < max_wait:
        await asyncio.sleep(0.25)
        waited += 0.25


STALE_OK = 3 * 86400        # an older copy is shown at once (and refreshed) if it is younger than this
_refreshing: set[str] = set()


async def cached(key: str, ttl: float, fn, *args, background: bool = False):
    """Run a blocking yfinance call with a cache, a concurrency cap and one retry.

    If the cached copy is out of date but not ancient, return it immediately and fetch a
    fresh one in the background, so a screen never waits on Yahoo for data it has seen.
    """
    hit = nse.cache_get(key, ttl)
    if hit is not None:
        return hit
    if not background:
        stale = nse.cache_get(key, STALE_OK)
        if stale is not None:
            if key not in _refreshing:
                _refreshing.add(key)

                async def refresh():
                    try:
                        await _fetch(key, ttl, fn, args, True)
                    except Exception:
                        pass
                    finally:
                        _refreshing.discard(key)
                asyncio.create_task(refresh())
            return stale
    return await _fetch(key, ttl, fn, args, background)


async def _fetch(key: str, ttl: float, fn, args, background: bool):
    global _interactive
    if background:
        await idle()
    else:
        _interactive += 1
    try:
        async with _sem:
            hit = nse.cache_get(key, ttl)
            if hit is not None:
                return hit
            for attempt in (1, 2):
                try:
                    data = await asyncio.to_thread(fn, *args)
                    break
                except YahooError:
                    raise
                except Exception as exc:
                    if attempt == 2:
                        raise YahooError(f"Yahoo Finance request failed: {exc}") from None
                    await asyncio.sleep(1)
    finally:
        if not background:
            _interactive -= 1
    nse.cache_put(key, data)
    return data


# ---------------------------------------------------------------- overview
OVERVIEW_FIELDS = [
    "longName", "sector", "industry", "website", "longBusinessSummary", "fullTimeEmployees",
    "currency", "financialCurrency", "currentPrice", "previousClose", "marketCap", "enterpriseValue",
    "trailingPE", "forwardPE", "priceToBook", "enterpriseToEbitda", "enterpriseToRevenue",
    "dividendYield", "payoutRatio", "trailingEps", "forwardEps", "bookValue",
    "returnOnEquity", "returnOnAssets", "operatingMargins", "ebitdaMargins", "profitMargins",
    "revenueGrowth", "earningsGrowth", "totalRevenue", "ebitda", "netIncomeToCommon",
    "totalDebt", "totalCash", "debtToEquity", "currentRatio", "freeCashflow",
    "sharesOutstanding", "floatShares", "heldPercentInsiders", "heldPercentInstitutions", "beta",
    "fiftyTwoWeekHigh", "fiftyTwoWeekLow", "averageVolume", "targetMeanPrice",
    "numberOfAnalystOpinions", "recommendationKey",
]


def _overview(symbol: str) -> dict:
    ticker = yf.Ticker(to_y(symbol))
    info = ticker.info or {}
    if not info.get("longName") and not info.get("marketCap"):
        raise YahooError(f"No company data found for {symbol}")
    out = {"symbol": symbol}
    for k in OVERVIEW_FIELDS:
        v = info.get(k)
        out[k] = v if isinstance(v, str) else _f(v)
    try:
        cal = ticker.calendar or {}
        dates = cal.get("Earnings Date") or []
        out["nextEarnings"] = dates[0].isoformat() if dates else None
    except Exception:
        out["nextEarnings"] = None
    return out


async def overview(symbol: str, background: bool = False) -> dict:
    return await cached(f"yf:ov:{symbol}", 12 * 3600, _overview, symbol, background=background)


# ---------------------------------------------------------------- price history
RANGE_DAYS = {"1M": 31, "3M": 92, "6M": 183, "1Y": 366, "3Y": 1096, "5Y": 1827, "10Y": 3653}
INTRADAY = {"1D": ("1d", "5m"), "5D": ("5d", "15m")}


def _history(symbol: str, rng: str) -> dict:
    t = yf.Ticker(to_y(symbol))
    intraday = rng in INTRADAY
    if intraday:
        period, interval = INTRADAY[rng]
        df = t.history(period=period, interval=interval, auto_adjust=False)
        start = None
    elif rng == "MAX":
        df, start = t.history(period="max", interval="1d", auto_adjust=False), None
    else:
        start = date(date.today().year, 1, 1) if rng == "YTD" else date.today() - timedelta(days=RANGE_DAYS.get(rng, 366))
        # Fetch 300 extra days so the 200-day average is defined across the visible window.
        df = t.history(start=start - timedelta(days=300), interval="1d", auto_adjust=False)
    if df is None or df.empty:
        raise YahooError(f"No price history for {symbol}")
    df = df.dropna(subset=["Close"])
    close = df["Close"]
    sma50, sma200 = close.rolling(50).mean(), close.rolling(200).mean()
    bars, s50, s200, events = [], [], [], []
    for ts, row in df.iterrows():
        if start and ts.date() < start:
            continue
        tm = int(ts.timestamp()) + IST_OFFSET if intraday else ts.strftime("%Y-%m-%d")
        bars.append({"time": tm, "open": round(float(row["Open"]), 2), "high": round(float(row["High"]), 2),
                     "low": round(float(row["Low"]), 2), "close": round(float(row["Close"]), 2),
                     "volume": int(row["Volume"]) if not math.isnan(row["Volume"]) else 0})
        if not intraday:
            if not math.isnan(sma50[ts]):
                s50.append({"time": tm, "value": round(float(sma50[ts]), 2)})
            if not math.isnan(sma200[ts]):
                s200.append({"time": tm, "value": round(float(sma200[ts]), 2)})
            if row.get("Dividends"):
                events.append({"time": tm, "type": "D", "value": round(float(row["Dividends"]), 2)})
            if row.get("Stock Splits"):
                events.append({"time": tm, "type": "S", "value": round(float(row["Stock Splits"]), 4)})
    if not bars:
        raise YahooError(f"No price history for {symbol} in range {rng}")
    return {"symbol": symbol, "range": rng, "intraday": intraday, "bars": bars,
            "sma50": s50, "sma200": s200, "events": events}


async def history(symbol: str, rng: str) -> dict:
    rng = rng.upper()
    ttl = 60 if rng in INTRADAY else 900
    return await cached(f"yf:hist:{symbol}:{rng}", ttl, _history, symbol, rng)


# ---------------------------------------------------------------- snapshots
def snapshot_blocking(symbols: list[str]) -> dict:
    """Price/return/trend metrics for many symbols from one batched 1-year download."""
    tickers = [to_y(s) for s in symbols]
    df = yf.download(tickers, period="1y", interval="1d", auto_adjust=False,
                     progress=False, threads=True, group_by="ticker")
    out = {}
    multi = isinstance(df.columns, pd.MultiIndex)
    for sym, tk in zip(symbols, tickers):
        try:
            sub = df[tk] if multi else df
            c = sub["Close"].dropna()
            if len(c) < 2:
                continue
            v = sub["Volume"].reindex(c.index).fillna(0)
            last, prev = float(c.iloc[-1]), float(c.iloc[-2])
            ret = lambda n: round((last / float(c.iloc[-1 - n]) - 1) * 100, 2) if len(c) > n else None
            hi, lo = float(sub["High"].max()), float(sub["Low"].min())
            avg20 = float(v.iloc[-21:-1].mean()) if len(v) > 21 else None
            out[sym] = {
                "last": round(last, 2), "prev": round(prev, 2), "chg": round((last / prev - 1) * 100, 2),
                "r1w": ret(5), "r1m": ret(21), "r3m": ret(63), "r6m": ret(126),
                "r1y": round((last / float(c.iloc[0]) - 1) * 100, 2) if len(c) > 200 else None,
                "hi52": round(hi, 2), "lo52": round(lo, 2), "from_hi": round((last / hi - 1) * 100, 2),
                "above50": bool(last > c.iloc[-50:].mean()) if len(c) >= 50 else None,
                "above200": bool(last > c.iloc[-200:].mean()) if len(c) >= 200 else None,
                "vol": int(v.iloc[-1]), "vol_ratio": round(float(v.iloc[-1]) / avg20, 2) if avg20 else None,
                "turnover": round(last * float(v.iloc[-1]) / CRORE, 1),
                "date": c.index[-1].strftime("%Y-%m-%d"),
            }
        except Exception:
            continue
    return out


def _snapshot_complete(symbols: list[str], key: str) -> dict:
    """Snapshot, with any symbol Yahoo skipped this time filled from the last good copy.

    Yahoo sometimes drops symbols from a batch when it is busy; caching that partial
    answer would blank those rows until the next refresh.
    """
    fresh = snapshot_blocking(symbols)
    missing = [s for s in symbols if s not in fresh]
    if missing:
        prev = nse.cache_get(key, STALE_OK) or {}
        uni_px = nse.cache_get("uni:px", 2 * 86400) or {}
        for s in missing:
            if s in prev:
                fresh[s] = prev[s]
            elif s in uni_px:
                fresh[s] = uni_px[s]
    return fresh


async def snapshot(symbols: list[str], ttl: float = 60) -> dict:
    symbols = sorted(set(symbols))
    if not symbols:
        return {}
    key = "yf:snap:" + ",".join(symbols)
    data = await cached(key, ttl, _snapshot_complete, symbols, key)
    missing = [s for s in symbols if s not in data]
    if missing:          # an older cached copy may itself be partial: fill from the Nifty 500 price table
        uni_px = nse.cache_get("uni:px", 2 * 86400) or {}
        data = {**data, **{s: uni_px[s] for s in missing if s in uni_px}}
    return data


CUES = [
    ("NIFTY", "^NSEI"), ("SENSEX", "^BSESN"), ("BANKNIFTY", "^NSEBANK"), ("NIFTY IT", "^CNXIT"),
    ("INDIA VIX", "^INDIAVIX"), ("USDINR", "INR=X"), ("BRENT", "BZ=F"), ("GOLD", "GC=F"),
    ("US 10Y", "^TNX"), ("S&P FUT", "ES=F"), ("NASDAQ FUT", "NQ=F"), ("NIKKEI", "^N225"),
    ("HANG SENG", "^HSI"),
]


def _cues() -> list:
    df = yf.download([t for _, t in CUES], period="5d", interval="1d", auto_adjust=False,
                     progress=False, threads=True, group_by="ticker")
    out = []
    for label, tk in CUES:
        try:
            c = df[tk]["Close"].dropna()
            last, prev = float(c.iloc[-1]), float(c.iloc[-2])
            out.append({"label": label, "ticker": tk, "last": round(last, 2),
                        "chg": round((last / prev - 1) * 100, 2), "date": c.index[-1].strftime("%Y-%m-%d")})
        except Exception:
            continue
    return out


async def cues() -> list:
    return await cached("yf:cues", 60, _cues)


def ist_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=IST_OFFSET)


def market_open() -> bool:
    now = ist_now()
    return now.weekday() < 5 and (9, 0) <= (now.hour, now.minute) <= (15, 45)
