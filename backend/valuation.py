"""Valuation bands: where a stock's P/E sits against its own history, built from NSE's filed quarterly EPS (trailing
twelve months) and daily prices. The band is as long as the filed history (NSE's structured results go back about
three years; older quarters are added as the terminal collects them)."""
import asyncio
import time

from . import nse, results, yahoo

_memo: dict[str, tuple[float, dict]] = {}


def _ttm(rows: list[dict]) -> list[tuple[str, float]]:
    """(available-from date, trailing-twelve-month EPS) for each quarter with four quarters before it."""
    out = []
    for i in range(3, len(rows)):
        q = rows[i - 3:i + 1]
        eps = [r.get("eps") for r in q]
        if None in eps:
            continue
        y, m, d = map(int, rows[i]["qe"].split("-"))
        avail = f"{y + (1 if m == 12 else 0)}-{(m % 12) + 2:02d}-15"     # results are out about six weeks after quarter end
        out.append((avail, sum(eps)))
    return out


def _closes(sym: str) -> list[tuple[str, float]]:
    import yfinance as yf
    df = yf.download(yahoo.to_y(sym), period="10y", interval="1wk", auto_adjust=False, progress=False)
    if df is None or df.empty:
        return []
    c = df["Close"]
    if hasattr(c, "columns"):
        c = c.iloc[:, 0]
    return [(i.strftime("%Y-%m-%d"), float(v)) for i, v in c.dropna().items()]


def band(sym: str) -> dict:
    sym = sym.upper()
    hit = _memo.get(sym)
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    basis, rows = results._rows(sym, None)
    ttm = _ttm(rows or [])
    if len(ttm) < 2:
        out = {"symbol": sym, "ok": False, "reason": "Fewer than 8 quarters of EPS on file; the band needs at least two years."}
        _memo[sym] = (time.time(), out)
        return out
    closes = _closes(sym)
    series = []
    for d, px in closes:
        eps = next((e for a, e in reversed(ttm) if a <= d), None)
        if eps and eps > 0:
            series.append((d, round(px / eps, 1)))
    if len(series) < 26:
        out = {"symbol": sym, "ok": False, "reason": "Not enough price history alongside the EPS history."}
        _memo[sym] = (time.time(), out)
        return out
    pes = sorted(p for _, p in series)
    cur_d, cur = series[-1]
    year_ago = next((p for d, p in reversed(series) if d <= f"{int(cur_d[:4]) - 1}{cur_d[4:]}"), None)
    pct = lambda v: round(sum(1 for p in pes if p <= v) / len(pes) * 100)
    q = lambda f: pes[min(len(pes) - 1, int(f * len(pes)))]
    out = {"symbol": sym, "ok": True, "basis": basis, "from": series[0][0], "to": cur_d, "years": round(len(series) / 52, 1),
           "pe": cur, "ttm_eps": round(ttm[-1][1], 2), "min": pes[0], "p10": q(0.1), "median": q(0.5), "p90": q(0.9), "max": pes[-1],
           "percentile": pct(cur), "pe_year_ago": year_ago, "percentile_year_ago": pct(year_ago) if year_ago else None,
           "series": series[-260:]}
    out["rerating"] = (out["percentile"] - out["percentile_year_ago"]) if out["percentile_year_ago"] is not None else None
    out["zone"] = "near the top of its range" if out["percentile"] >= 85 else "near the bottom of its range" if out["percentile"] <= 15 else "mid-range"
    _memo[sym] = (time.time(), out)
    return out


async def band_async(sym: str) -> dict:
    try:
        await asyncio.wait_for(results.ensure_history(sym.upper()), 20)
    except Exception:
        pass
    await yahoo.idle()
    async with yahoo._sem:
        return await asyncio.to_thread(band, sym)


def market(limit: int = 300) -> list[dict]:
    """Every company already banded, with re-rating (move in its own percentile over the year)."""
    from . import notify
    watch = notify._watch()
    out = []
    for sym, (_t, b) in list(_memo.items()):
        if b.get("ok"):
            out.append({k: b.get(k) for k in ("symbol", "pe", "median", "min", "max", "percentile", "percentile_year_ago", "rerating", "zone", "years")}
                       | {"mine": sym in watch})
    out.sort(key=lambda r: (not r["mine"], -(abs(r["rerating"] or 0))))
    return out[:limit]


async def run_forever() -> None:
    """Band your names and every company with enough filed history, a few at a time."""
    from . import notify
    await asyncio.sleep(240)
    while True:
        try:
            syms = sorted(notify._watch()) + [r[0] for r in nse.db.execute(
                "SELECT symbol FROM results GROUP BY symbol HAVING COUNT(DISTINCT qe) >= 8").fetchall()]
            for s in dict.fromkeys(syms):
                hit = _memo.get(s)
                if hit and time.time() - hit[0] < 6 * 3600:
                    continue
                await band_async(s)
                await asyncio.sleep(3)
        except Exception:
            pass
        await asyncio.sleep(1800)
