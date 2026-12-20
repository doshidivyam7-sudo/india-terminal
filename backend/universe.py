"""The research universe: Nifty 500 members with industry, prices and fundamentals.

Membership and industries come from NSE's index constituent files. Prices are
refreshed in the background from one batched Yahoo download; fundamentals are
crawled slowly (one company a second) once a day and stored, so screens, the
sector map and peer tables never wait on the network.
"""
import asyncio
import csv
import io
import logging
import re
import time

import httpx

from . import nse, yahoo

log = logging.getLogger("universe")
BASE = "https://nsearchives.nseindia.com/content"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) personal-research-terminal",
    "Accept": "text/csv,application/xml,*/*",
}
INDEX_FILES = [("N50", "ind_nifty50list"), ("NN50", "ind_niftynext50list"),
               ("MID150", "ind_niftymidcap150list"), ("SML250", "ind_niftysmallcap250list")]
FUND_FIELDS = {
    "mcap": "marketCap", "pe": "trailingPE", "fpe": "forwardPE", "pb": "priceToBook",
    "ev_ebitda": "enterpriseToEbitda", "roe": "returnOnEquity", "de": "debtToEquity",
    "opm": "operatingMargins", "npm": "profitMargins", "rev_g": "revenueGrowth",
    "eps_g": "earningsGrowth", "dy": "dividendYield",
}

members: dict[str, dict] = {}     # symbol -> {symbol, name, industry, idx}
master: list[list[str]] = []      # [symbol, company name] for every NSE-listed equity
status = {"px_updated": None, "fund_done": 0, "fund_total": 0, "fund_running": False}


def norm(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    s = re.sub(r"\b(limited|ltd)\b", "", s)
    return re.sub(r"\s+", "", s)


_by_name: dict[str, str] = {}


def symbol_for_name(company: str) -> str | None:
    return _by_name.get(norm(company))


async def _csv(client: httpx.AsyncClient, path: str) -> list[list[str]]:
    r = await client.get(f"{BASE}/{path}")
    r.raise_for_status()
    rows = list(csv.reader(io.StringIO(r.text)))
    return [[c.strip() for c in row] for row in rows[1:] if len(row) > 2]


async def load() -> None:
    """Load index membership and the full symbol master (cached for a day)."""
    global members, master, _by_name
    data = nse.cache_get("uni:static", 24 * 3600)
    if data is None:
        async with httpx.AsyncClient(headers=HEADERS, timeout=30, follow_redirects=True) as client:
            n500 = await _csv(client, "indices/ind_nifty500list.csv")
            tiers = {}
            for code, name in INDEX_FILES:
                for row in await _csv(client, f"indices/{name}.csv"):
                    tiers[row[2]] = code
            eq = await _csv(client, "equities/EQUITY_L.csv")
        data = {
            "members": [{"symbol": r[2], "name": r[0], "industry": r[1], "idx": tiers.get(r[2], "")} for r in n500],
            "master": [[r[0], r[1]] for r in eq],
        }
        nse.cache_put("uni:static", data)
    members = {m["symbol"]: m for m in data["members"]}
    master = data["master"]
    _by_name = {norm(name): sym for sym, name in master}
    for m in members.values():
        _by_name.setdefault(norm(m["name"]), m["symbol"])


def search(q: str, limit: int = 12) -> list[dict]:
    """Rank securities for the command-line autocomplete: symbol first, then name."""
    q = q.strip().upper()
    if not q:
        return []
    qn = re.sub(r"[^A-Z0-9]", "", q)
    scored = []
    for sym, name in master:
        up = name.upper()
        if sym == q:
            score = 0
        elif sym.startswith(q):
            score = 1
        elif up.startswith(q):
            score = 2
        elif any(w.startswith(q) for w in up.split()):
            score = 3
        elif qn and qn in re.sub(r"[^A-Z0-9]", "", up):
            score = 4
        elif q in sym:
            score = 5
        else:
            continue
        m = members.get(sym)
        tier = {"N50": 0, "NN50": 1, "MID150": 2, "SML250": 3}.get(m["idx"], 4) if m else 5
        scored.append((score, tier, len(sym), sym, name, m["industry"] if m else ""))
    scored.sort()
    return [{"symbol": s[3], "name": s[4], "industry": s[5]} for s in scored[:limit]]


_rows_memo = {"at": 0.0, "rows": []}


def rows() -> list[dict]:
    if time.time() - _rows_memo["at"] < 20 and _rows_memo["rows"]:
        return _rows_memo["rows"]
    _rows_memo.update(at=time.time(), rows=_rows())
    return _rows_memo["rows"]


def _rows() -> list[dict]:
    px = nse.cache_get("uni:px", 10 * 24 * 3600) or {}
    fund = nse.cache_get("uni:fund", 30 * 24 * 3600) or {}
    out = []
    for sym, m in members.items():
        row = dict(m)
        row.update(px.get(sym) or {})
        row.update({k: v for k, v in (fund.get(sym) or {}).items() if k != "ts"})
        out.append(row)
    return out


async def refresh_prices() -> None:
    syms = list(members)
    px = {}
    # Small batches, so interactive requests waiting on the Yahoo lock get a turn in between.
    for i in range(0, len(syms), 40):
        chunk = syms[i:i + 40]
        await yahoo.idle()
        async with yahoo._sem:
            try:
                px.update(await asyncio.to_thread(yahoo.snapshot_blocking, chunk))
            except Exception as exc:
                log.warning("price snapshot chunk failed: %s", exc)
        await asyncio.sleep(0.3)
        if px:
            nse.cache_put("uni:px", {**(nse.cache_get("uni:px", 10 * 24 * 3600) or {}), **px})
    if px:
        nse.cache_put("uni:px", px)
        status["px_updated"] = time.time()


def slim(ov: dict) -> dict:
    rec = {k: ov.get(src) for k, src in FUND_FIELDS.items()}
    rec["yindustry"] = ov.get("industry")
    rec["ts"] = time.time()
    return rec


async def crawl_fundamentals() -> None:
    """Fetch each member's overview about once a second; skip ones fresher than a day."""
    fund = nse.cache_get("uni:fund", 30 * 24 * 3600) or {}
    order = sorted(members.values(), key=lambda m: {"N50": 0, "NN50": 1, "MID150": 2, "SML250": 3}.get(m["idx"], 4))
    todo = [m["symbol"] for m in order if time.time() - (fund.get(m["symbol"]) or {}).get("ts", 0) > 24 * 3600]
    status.update(fund_total=len(members), fund_done=len(members) - len(todo), fund_running=bool(todo))
    failures = 0
    for n, sym in enumerate(todo, 1):
        try:
            fund[sym] = slim(await yahoo.overview(sym, background=True))
            failures = 0
        except Exception:
            failures += 1
            fund.setdefault(sym, {})["ts"] = time.time() - 20 * 3600   # retry in ~4 hours
            if failures >= 8:           # probably rate-limited: back off
                await asyncio.sleep(600)
                failures = 0
        status["fund_done"] += 1
        if n % 20 == 0 or n == len(todo):
            nse.cache_put("uni:fund", fund)
        await asyncio.sleep(1.0)
    status["fund_running"] = False


async def run_forever() -> None:
    while not members:
        try:
            await load()
        except Exception as exc:
            log.warning("universe load failed: %s", exc)
            await asyncio.sleep(60)
    last_crawl = 0.0
    while True:
        try:
            await refresh_prices()
        except Exception as exc:
            log.warning("price refresh failed: %s", exc)
        if time.time() - last_crawl > 6 * 3600:
            last_crawl = time.time()
            asyncio.create_task(crawl_fundamentals())
        await asyncio.sleep(600 if yahoo.market_open() else 3600)
