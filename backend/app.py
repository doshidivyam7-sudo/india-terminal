"""India research terminal — API server.

Run from the project root:
    .venv\\Scripts\\python.exe -m uvicorn backend.app:app --port 8787
"""
import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException
import httpx
import orjson
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import ai, bot, breakers, funding, groww, guidance, holdings, insider, monthly, omni, orders, react, redflags, rsum, season, usmkt, valuation, watchdog, wrap, backfill, concalls, drhp, filings, notify, research, results, financials as fin_mod, news, nse, personal, social, universe, xfeed, yahoo

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
DEFAULT_WATCHLIST = ["RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "LT", "ITC", "SBIN"]


@asynccontextmanager
async def lifespan(_app):
    try:
        await universe.load()
    except Exception:
        pass  # run_forever keeps retrying
    tasks = [asyncio.create_task(universe.run_forever()), asyncio.create_task(filings.poll_forever()),
             asyncio.create_task(news.poll_forever()),
             asyncio.create_task(personal.alert_loop()),
             asyncio.create_task(xfeed.poll_forever()), asyncio.create_task(social.poll_forever()),
             asyncio.create_task(drhp.poll_forever()), asyncio.create_task(drhp.history_forever()),
             asyncio.create_task(drhp.reader_forever()), asyncio.create_task(_loop_watch()), asyncio.create_task(prewarm_forever()), asyncio.create_task(prewarm_market()),
             asyncio.create_task(filings.api_forever()), asyncio.create_task(filings.bse_forever()), asyncio.create_task(backfill.run_forever())]
    filings.listeners.append(notify.on_filing)
    filings.listeners.append(results.note_filing)
    results.filed_hooks.append(notify.on_result_filed)
    rsum.summary_hooks.append(notify.on_summary)
    filings.listeners.append(redflags.on_filing)
    redflags.listeners.append(notify.on_flag)
    holdings.listeners.append(notify.on_holding)
    holdings.listeners.append(_pledge_flag)
    breakers.listeners.append(notify.on_breaker)
    orders.listeners.append(notify.on_order)
    insider.listeners.append(notify.on_insider)
    funding.listeners.append(notify.on_funding)
    from . import growth as _growth, mgmt as _mgmt
    _growth.listeners.append(notify.on_growth)
    from . import guru as _guru
    holdings.listeners.append(_guru.on_holding)
    filings.listeners.append(_mgmt.on_filing)
    usmkt.listeners.append(notify.on_fda)
    results.subscribers_hook.append(lambda sym, company, basis, qe: breakers.check(sym))
    rsum.summary_hooks.append(lambda sym, *a: breakers.check(sym) if sym else None)
    holdings.listeners.append(lambda kind, d: breakers.check(d.get('symbol')) if kind in ('shp', 'pledge') and d.get('symbol') else None)
    rsum.highlight_hooks.append(notify.on_highlights)
    personal.alert_listeners.append(notify.on_price_alert)
    drhp.offer_listeners.append(notify.on_offer_doc)
    results.subscribers_hook.append(notify.on_result)
    results.subscribers_hook.append(lambda sym, company, basis, qe: filings.announce(sym, company, f"Results filed ({basis}, quarter to {qe})", time.strftime("%Y-%m-%d %H:%M:%S")))
    tasks += [asyncio.create_task(notify.run_forever()), asyncio.create_task(results.poll_forever()),
              asyncio.create_task(concalls.run_forever()), asyncio.create_task(concalls.backfill_forever()), asyncio.create_task(ai.warm()), asyncio.create_task(research.brief_forever()),
              asyncio.create_task(rsum.run_forever()), asyncio.create_task(rsum.feed_forever()),
              asyncio.create_task(rsum.fast_forever()), asyncio.create_task(react.run_forever()),
              asyncio.create_task(watchdog.run_forever()), asyncio.create_task(bot.run_forever()),
              asyncio.create_task(results.catch_up_forever()), asyncio.create_task(groww.run_forever(react.in_play)),
              asyncio.create_task(redflags.run_forever()), asyncio.create_task(holdings.run_forever()),
              asyncio.create_task(guidance.run_forever()), asyncio.create_task(monthly.run_forever()),
              asyncio.create_task(season.run_forever()), asyncio.create_task(valuation.run_forever()),
              asyncio.create_task(breakers.run_forever()), asyncio.create_task(insider.run_forever()),
              asyncio.create_task(orders.run_forever()), asyncio.create_task(funding.run_forever()),
              asyncio.create_task(usmkt.run_forever()), asyncio.create_task(wrap.run_forever()),
              asyncio.create_task(__import__('backend.pulse', fromlist=['x']).run_forever()),
              asyncio.create_task(__import__('backend.growth', fromlist=['x']).run_forever()),
              asyncio.create_task(__import__('backend.weekly', fromlist=['x']).run_forever()),
              asyncio.create_task(__import__('backend.resday', fromlist=['x']).run_forever()),
              asyncio.create_task(_guru_warm())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="India Terminal", lifespan=lifespan)


LOCAL_HOSTS = {"127.0.0.1:8787", "localhost:8787"}
LOCAL_ORIGINS = {"http://127.0.0.1:8787", "http://localhost:8787"}


@app.middleware("http")
async def only_this_computer(request, call_next):
    """Any website open in your browser can send requests to this address. Refuse anything that does not come
    from the terminal's own page: changes from another site's page, and requests addressed to another host name
    (DNS rebinding)."""
    from fastapi.responses import JSONResponse
    host = request.headers.get("host", "")
    if host not in LOCAL_HOSTS:
        return JSONResponse({"detail": "Requests must be addressed to 127.0.0.1:8787"}, status_code=403)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin and origin not in LOCAL_ORIGINS:
        return JSONResponse({"detail": "Changes are accepted only from the terminal's own page"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def revalidate_interface(request, call_next):
    """Make browsers re-check the interface files, so an update shows on the next reload."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def fail(exc: Exception):
    raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/nse/{tool}")
async def nse_tool(tool: str, args: dict = Body(default={})):
    if tool not in nse.TOOLS:
        raise HTTPException(status_code=404, detail=f"Unknown tool {tool}")
    try:
        return await nse.call(tool, args)
    except nse.NseError as exc:
        fail(exc)


# ---- securities -----------------------------------------------------------
@app.get("/api/search")
def search(q: str):
    return omni.securities(q, 12)


@app.get("/api/omni")
def omni_search(q: str):
    """The command bar: what the text most likely means, and the companies it could name (with prices)."""
    return omni.omni(q[:200])


@app.get("/api/omni/docs")
def omni_docs(q: str):
    """Filings, news, offer documents and transcripts for the text in the command bar."""
    return omni.docs(q[:200])


@app.get("/api/security/{symbol}")
def security(symbol: str):
    """Identity of a symbol: name, industry, index tier (empty if unknown)."""
    sym = symbol.upper()
    m = universe.members.get(sym)
    if m:
        return m
    name = next((n for s, n in universe.master if s == sym), None)
    if not name:
        raise HTTPException(status_code=404, detail=f"{sym} is not an NSE-listed equity")
    return {"symbol": sym, "name": name, "industry": "", "idx": ""}


@app.get("/api/overview/{symbol}")
async def overview(symbol: str):
    try:
        return await yahoo.overview(symbol.upper())
    except yahoo.YahooError as exc:
        fail(exc)


@app.get("/api/financials/{symbol}")
async def financials(symbol: str):
    try:
        return await fin_mod.financials(symbol.upper())
    except yahoo.YahooError as exc:
        fail(exc)


@app.get("/api/history")
async def history(symbol: str, range: str = "1Y"):
    try:
        data = await yahoo.history(symbol if symbol.startswith("^") else symbol.upper(), range)
        # Thirty years of daily bars is ~1 MB: serialise it directly rather than through FastAPI's encoder.
        return Response(orjson.dumps(data, option=orjson.OPT_SERIALIZE_NUMPY), media_type="application/json")
    except yahoo.YahooError as exc:
        fail(exc)


@app.get("/api/index_history")
async def index_history(name: str, months: int = 12):
    """NSE-sourced history for indices Yahoo does not carry (about one year available)."""
    try:
        return await nse.index_history(name, max(1, min(months, 60)))
    except nse.NseError as exc:
        fail(exc)


@app.get("/api/snapshot")
async def snapshot(symbols: str):
    syms = [s.strip() for s in symbols.split(",") if s.strip()][:60]
    try:
        return await yahoo.snapshot(syms)
    except yahoo.YahooError as exc:
        fail(exc)


@app.get("/api/peers/{symbol}")
async def peers(symbol: str):
    """Peer set for relative valuation: same Yahoo industry within the same NSE sector."""
    sym = symbol.upper()
    rows = {r["symbol"]: r for r in universe.rows()}
    me = rows.get(sym)
    try:
        mine = await yahoo.overview(sym)
    except yahoo.YahooError as exc:
        fail(exc)
    tier = {"N50": 0, "NN50": 1, "MID150": 2, "SML250": 3}
    if me:
        sector = [r for r in rows.values() if r["industry"] == me["industry"] and r["symbol"] != sym]
        same = [r for r in sector if r.get("yindustry") and r.get("yindustry") == mine.get("industry")]
        pool = same if len(same) >= 3 else sector
        basis = (mine.get("industry") if len(same) >= 3 else me["industry"]) or me["industry"]
        pool.sort(key=lambda r: (-(r.get("mcap") or 0), tier.get(r["idx"], 4)))
        picks = [r["symbol"] for r in pool[:11]]
    else:
        picks, basis = [], "not in Nifty 500 — no peer set"
    async def one(s):
        try:
            return mine if s == sym else await yahoo.overview(s)
        except yahoo.YahooError:
            return None
    names = [sym] + picks
    out = []
    for s, ov in zip(names, await asyncio.gather(*[one(s) for s in names])):
        if not ov:
            continue
        px = rows.get(s) or {}
        out.append({
            "symbol": s, "name": ov.get("longName"), "mcap": ov.get("marketCap"),
            "pe": ov.get("trailingPE"), "fpe": ov.get("forwardPE"), "pb": ov.get("priceToBook"),
            "ev_ebitda": ov.get("enterpriseToEbitda") if ov.get("currency") == ov.get("financialCurrency") else None,
            "roe": ov.get("returnOnEquity"), "opm": ov.get("operatingMargins"), "npm": ov.get("profitMargins"),
            "rev_g": ov.get("revenueGrowth"), "eps_g": ov.get("earningsGrowth"), "dy": ov.get("dividendYield"),
            "r1m": px.get("r1m"), "r1y": px.get("r1y"),
        })
    return {"symbol": sym, "basis": basis, "rows": out}


# ---- market ---------------------------------------------------------------
@app.get("/api/universe")
def get_universe():
    return {"rows": universe.rows(), **universe.status}


@app.get("/api/cues")
async def cues():
    try:
        return {"cues": await yahoo.cues(), "market_open": yahoo.market_open()}
    except yahoo.YahooError as exc:
        fail(exc)


@app.get("/api/news")
def market_news(cat: str = "ALL", q: str = "", limit: int = 200):
    """The stored news wire. cat=WATCH keeps headlines naming a watchlist company."""
    watch = None
    if cat.upper() == "WATCH":
        watch = [r[0] for r in nse.db.execute("SELECT symbol FROM watchlist").fetchall()]
    return news.query(cat, q.strip()[:60], watch, max(1, min(limit, 500)))


@app.get("/api/stream")
async def stream():
    """Server-sent events: each new filing is pushed to the browser the moment it is stored."""
    import json as _json
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    filings.subscribers.add(queue)

    async def events():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20)
                    yield f"event: filing\ndata: {_json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            filings.subscribers.discard(queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def prewarm_forever():
    """Fetch the data for your watchlist and portfolio ahead of time, so opening them is instant."""
    await asyncio.sleep(20)
    while True:
        syms = list(dict.fromkeys(_watch() + [r[0] for r in nse.db.execute("SELECT symbol FROM holdings").fetchall()]))
        for sym in syms[:40]:
            for job in (lambda: yahoo.overview(sym, background=True), lambda: fin_mod.financials(sym),
                        lambda: yahoo.history(sym, "1Y"), lambda: news.company(_name(sym))):
                try:
                    await job()
                except Exception:
                    pass
                await asyncio.sleep(1)
        for _ in range(60):
            try:
                await yahoo.cues()
            except Exception:
                pass
            await asyncio.sleep(55)


async def prewarm_market():
    """Keep the market screens' NSE data fresh in the cache, so WEI and friends open instantly."""
    from datetime import date
    await asyncio.sleep(5)
    while True:
        today = date.today().isoformat()
        jobs = [("get_index_snapshot", {"date": "today", "filter": ""}), ("get_market_breadth", {"date": today})]
        jobs += [("get_index_movers", {"date": "today", "period": p, "n": 25, "scope": "equity"}) for p in ("1D", "1W", "1M", "3M", "6M", "1Y")]
        for tool, args in jobs:
            try:
                await nse.call(tool, args)
            except Exception:
                pass
        await asyncio.sleep(600)


def _name(sym: str) -> str:
    m = universe.members.get(sym)
    return m["name"] if m else next((n for s, n in universe.master if s == sym), sym)


LOOP_LAG: list = []


STALL_STACKS = []


async def _loop_watch():
    """Record how late the event loop wakes up: anything large means something blocked it."""
    import logging, os
    if os.environ.get("TERMINAL_DEBUG_LOOP"):
        loop = asyncio.get_running_loop()
        loop.set_debug(True)
        loop.slow_callback_duration = 0.2
        logging.getLogger("asyncio").setLevel(logging.WARNING)
    import sys, threading, traceback
    loop_thread = threading.get_ident()
    beat = [time.perf_counter()]

    def sampler():
        """When the loop is late by 0.5 s, record where its thread is stuck."""
        while True:
            time.sleep(0.25)
            if time.perf_counter() - beat[0] > 0.6:
                frame = sys._current_frames().get(loop_thread)
                if frame:
                    stack = "".join(traceback.format_stack(frame, limit=12)[-6:])
                    STALL_STACKS.append((time.strftime("%H:%M:%S"), stack))
                    del STALL_STACKS[:-30]
                beat[0] = time.perf_counter()          # one sample per stall
    threading.Thread(target=sampler, daemon=True).start()
    while True:
        beat[0] = time.perf_counter()
        t0 = time.perf_counter()
        await asyncio.sleep(0.1)
        lag = time.perf_counter() - t0 - 0.1
        if lag > 0.05:
            LOOP_LAG.append((time.strftime("%H:%M:%S"), round(lag * 1000)))
            del LOOP_LAG[:-200]


def _pledge_flag(kind: str, d: dict) -> None:
    """A rising pledge goes into the red-flag list as well."""
    if kind != "pledge":
        return
    flag = {"id": f"PLEDGE|{d.get('symbol')}|{d.get('asof')}", "symbol": d.get("symbol"), "company": d.get("company"),
            "published": time.strftime("%Y-%m-%d %H:%M:%S"), "code": "PLEDGE_UP", "label": "Promoter pledge increased",
            "severity": "HIGH" if (d.get("now") or 0) - (d.get("before") or 0) >= 10 else "MED",
            "detail": f"Pledged share of promoter holding rose from {d.get('before')}% to {d.get('now')}%", "link": ""}
    cur = nse.db.execute("INSERT OR IGNORE INTO redflags VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (flag["id"], flag["symbol"], flag["company"], flag["published"], flag["code"], flag["label"], flag["severity"],
                          flag["detail"], "", time.time()))
    nse.db.commit()


def _mine() -> set:
    return notify._watch()


# ---- red flags
@app.get("/api/flags")
def flags_list(days: int = 30, severity: str | None = None):
    return redflags.query(None, max(1, min(days, 3650)), severity, _mine())


@app.get("/api/flags/{symbol}")
def flags_company(symbol: str):
    return redflags.query(symbol, 3650, None, _mine())


# ---- ownership
@app.get("/api/holdings")
def holdings_market():
    return {"movers": holdings.movers(), "pledges": holdings.pledges(), "deals": holdings.deals(days=10), "sast": holdings.sast_list(),
            "mine": sorted(_mine()), **holdings.status}


@app.get("/api/holdings/{symbol}")
async def holdings_company(symbol: str):
    sym = symbol.upper()
    if not holdings.history(sym, 1) and nse.cache_get("shp:hist:" + sym, 86400) is None:
        try:                                   # first look at a company: fetch its quarters now
            async with httpx.AsyncClient(headers=holdings.HEADERS, timeout=30, follow_redirects=True) as c:
                await c.get(holdings.BASE + "/companies-listing/corporate-filings-shareholding-pattern")
                await holdings._index_history(c, sym)
                for s, qe, b, url in nse.db.execute("SELECT symbol, qe, broadcast, xbrl FROM shp_index WHERE symbol = ? ORDER BY qe DESC LIMIT 4", (sym,)).fetchall():
                    await holdings._read_xbrl(c, s, qe, b, url)
                    await asyncio.sleep(1.5)
                nse.db.commit()
        except Exception:
            pass
    return {"change": holdings.change(sym), "history": holdings.history(sym, 6), "pledges": holdings.pledges(sym),
            "deals": holdings.deals(sym), "sast": holdings.sast_list(sym)}


# ---- guidance
@app.get("/api/guidance")
def guidance_all():
    return {"items": guidance.overview(), **guidance.status}


@app.get("/api/guidance/{symbol}")
def guidance_company(symbol: str):
    return guidance.company(symbol)


# ---- monthly updates
@app.get("/api/monthly")
def monthly_all():
    return {"items": monthly.latest(), **monthly.status}


@app.get("/api/monthly/{symbol}")
def monthly_company(symbol: str):
    return monthly.company(symbol)


# ---- results season
@app.get("/api/season/preview")
async def season_preview(days: int = 21):
    return {"items": await season.preview_async(max(1, min(days, 60)))}


@app.get("/api/season/peers/{symbol}")
async def season_peers(symbol: str):
    return await season.peers_async(symbol)


@app.get("/api/season/reactions")
def season_reactions():
    return season.reaction_stats()


# ---- valuation bands
@app.get("/api/valuation")
def valuation_market():
    return {"items": valuation.market()}


@app.get("/api/valuation/{symbol}")
async def valuation_company(symbol: str):
    return await valuation.band_async(symbol)


# ---- thesis breakers
@app.get("/api/breakers")
def breakers_list(symbol: str | None = None):
    return breakers.listing(symbol)


@app.post("/api/breakers")
def breakers_add(data: dict = Body(...)):
    try:
        return breakers.add(str(data.get("symbol", "")), str(data.get("metric", "")), str(data.get("op", "")), float(data.get("value")), str(data.get("note") or ""))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/breakers/{bid}")
def breakers_delete(bid: int):
    breakers.remove(bid)
    return breakers.listing()


# ---- insider trades, orders, fund raising, US layer, evening wrap
@app.get("/api/insider")
def insider_market(days: int = 30):
    return insider.market(max(1, min(days, 365)))


@app.get("/api/insider/{symbol}")
def insider_company(symbol: str):
    return {"items": insider.company(symbol)}


@app.get("/api/orders")
def orders_market(days: int = 60):
    return orders.market(max(1, min(days, 365)))


@app.get("/api/orders/{symbol}")
def orders_company(symbol: str):
    return {"items": orders.company(symbol)}


@app.get("/api/funding")
def funding_market(days: int = 90):
    return funding.market(max(1, min(days, 730)))


@app.get("/api/funding/{symbol}")
def funding_company(symbol: str):
    return {"items": funding.company(symbol)}


@app.get("/api/us")
async def us_layer():
    return {"adrs": (await usmkt.adrs())["items"], "fda": usmkt.fda_list(), **usmkt.status}


@app.get("/api/wrap")
def wrap_preview():
    return {"text": wrap.text()}


@app.get("/api/groww")
def groww_status():
    return groww.public()


@app.post("/api/groww")
async def groww_setup(data: dict = Body(...)):
    """Save Groww keys after checking them with one price request. {api_key, totp_secret} or {access_token}; {"reset": true} removes them."""
    if data.get("reset"):
        groww.save({})
        groww._client.update(api=None, made=0)
        groww.status.update(state="not set up", error=None)
        return groww.public()
    cfg = {k: str(data.get(k) or "").strip() for k in ("api_key", "totp_secret", "access_token")}
    if not ((cfg["api_key"] and cfg["totp_secret"]) or cfg["access_token"]):
        raise HTTPException(status_code=400, detail="Enter an API key and its TOTP secret, or an access token.")
    res = await groww.test(cfg)
    return {**res, **groww.public()}


@app.get("/api/indices/live")
async def indices_live():
    return await react.indices()


@app.get("/api/health")
async def health():
    rows = await watchdog.checks()
    return {"ok": all(r[1] for r in rows), "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in rows]}


@app.get("/api/debug")
def debug():
    return {"slow_sql": sorted(nse.SLOW, reverse=True)[:40], "loop_stalls": LOOP_LAG[-40:], "stall_stacks": STALL_STACKS[-15:]}


# ---- results cockpit
@app.get("/api/results/summaries")
async def results_summaries(hours: float = 36):
    if hours == 36:
        return await rsum.cached_feed()
    return await asyncio.to_thread(rsum.feed, max(1, min(hours, 96)))


@app.get("/api/results/latest")
def results_latest(hours: float = 48):
    return results.latest(max(1, min(hours, 24 * 14)))


@app.get("/api/results/{symbol}")
async def results_company(symbol: str, basis: str | None = None):
    try:
        await asyncio.wait_for(results.ensure_history(symbol.upper()), 15)
    except Exception:
        pass                      # NSE unreachable or slow: show what is already stored
    return results.company(symbol.upper(), basis)


# ---- phone alerts
@app.get("/api/telegram")
def telegram_status():
    return notify.public()


@app.post("/api/telegram")
async def telegram_update(data: dict = Body(...)):
    if data.get("token"):
        return await notify.set_token(data["token"])
    cfg = notify.settings()
    for k in ("filings", "results"):
        if data.get(k) in ("watchlist", "all", "off"):
            cfg[k] = data[k]
    for k in ("price_alerts", "drhp", "brief"):
        if isinstance(data.get(k), bool):
            cfg[k] = data[k]
    if data.get("reset"):
        cfg.update(token="", chat_id=None)
    notify.save(cfg)
    if data.get("test"):
        notify.send("TEST | India Terminal alerts are working.")
    return notify.public()


# ---- concall library
@app.get("/api/concalls")
def concall_library(symbol: str | None = None):
    return concalls.library(symbol)


@app.get("/api/concalls/search")
def concall_search(q: str, symbol: str | None = None):
    return concalls.search(q[:300], symbol)


@app.get("/api/concalls/upcoming")
def concall_upcoming():
    return concalls.upcoming()


# ---- AI assistant
@app.get("/api/ai")
async def ai_status():
    return await ai.status()


@app.post("/api/ai")
async def ai_ask(data: dict = Body(...)):
    if data.get("model"):
        ai.set_model(str(data["model"]))
        return await ai.status()
    src, question = str(data.get("src") or ""), str(data.get("question") or "").strip()
    if not (src and question):
        raise HTTPException(status_code=400, detail="Choose a document and type a question")
    return {"job": ai.start(src, question)}


@app.get("/api/growth")
def growth_market(days: int = 60):
    from . import growth
    return growth.market(max(1, min(days, 365)))


@app.get("/api/growth/{symbol}")
def growth_company(symbol: str):
    from . import growth
    return {"items": growth.company(symbol)}


@app.get("/api/mgmt")
def mgmt_market(days: int = 30, symbol: str | None = None, senior: bool = False):
    from . import mgmt
    return mgmt.query(max(1, min(days, 730)), symbol, senior)


@app.get("/api/why")
async def why_movers(mine: bool = False, min_move: float = 3.0):
    from . import why
    return await asyncio.to_thread(why.movers, 40, min_move, mine)


@app.get("/api/weekly")
async def weekly_preview():
    from . import weekly
    return {"text": await asyncio.to_thread(weekly.text)}


async def _guru_warm():
    """The super-investor tables take ~20 s to build from every shareholding filing: build them in the background."""
    from . import guru
    await asyncio.sleep(200)
    while True:
        try:
            guru._memo["at"] = 0.0
            await asyncio.to_thread(guru.holdings)
        except Exception:
            pass
        await asyncio.sleep(1700)


@app.get("/api/guru")
async def guru_board():
    from . import guru
    return await asyncio.to_thread(guru.summary)


@app.get("/api/guru/{name}")
async def guru_one(name: str):
    from . import guru
    return {"items": await asyncio.to_thread(guru.of, name)}


@app.get("/api/volx")
async def volume_spikes(min_ratio: float = 2.5):
    from . import volx
    return await asyncio.to_thread(volx.spikes, max(1.5, min_ratio))


@app.get("/api/resday")
async def results_today():
    from . import resday
    return {"items": await asyncio.to_thread(resday.today_list, False)}


@app.get("/api/chart/{symbol}.png")
async def chart_png(symbol: str, rng: str = "1Y"):
    from fastapi.responses import Response
    from . import chart
    data, _cap = await chart.png(symbol, rng)
    return Response(data, media_type="image/png")


@app.get("/api/concalls/coverage")
def concalls_coverage():
    return concalls.coverage()


@app.get("/api/version")
def web_version():
    """When the screens' code last changed: an open terminal reloads itself to pick up new functions."""
    return {"v": max(int(f.stat().st_mtime) for f in WEB_DIR.iterdir() if f.suffix in (".js", ".css", ".html"))}


@app.get("/api/ideas")
def ideas_list(refresh: bool = False):
    from . import ideas
    return ideas.ranked(refresh)


@app.get("/api/pulse")
def pulse_now():
    from . import pulse
    return {"items": pulse.snapshot(), **pulse.status}


@app.get("/snap/{symbol}")
async def snap_page(symbol: str, ai: int = 0):
    from fastapi.responses import HTMLResponse
    from . import snap
    return HTMLResponse(await snap.page(symbol, bool(ai)))


@app.post("/api/copilot")
async def copilot_start(data: dict = Body(...)):
    """{kind: CHAT|PREP|DIFF, symbol, question?} -> {job}; follow it at /api/ai/job/{job}."""
    from . import copilot
    kind, sym = str(data.get("kind") or "CHAT").upper(), str(data.get("symbol") or "").upper()
    if kind not in ("CHAT", "PREP", "DIFF") or not sym:
        raise HTTPException(status_code=400, detail="Choose a company and what to do")
    if kind == "CHAT" and not str(data.get("question") or "").strip():
        raise HTTPException(status_code=400, detail="Type a question")
    return {"job": copilot.start(kind, sym, str(data.get("question") or ""))}


@app.get("/api/ai/fast")
def ai_fast_status():
    from . import fastai
    return fastai.public()


@app.post("/api/ai/fast")
async def ai_fast_setup(data: dict = Body(...)):
    """{provider, key} to connect (checked before saving); {enabled: true|false} to switch; {forget: true} to remove the key."""
    from . import fastai
    if data.get("forget"):
        return fastai.forget()
    if "enabled" in data and not data.get("key"):
        return fastai.set_enabled(bool(data["enabled"]))
    res = await fastai.connect(str(data.get("provider") or ""), str(data.get("key") or ""))
    return {**res, **fastai.public()}


@app.get("/api/ai/job/{job_id}")
def ai_job(job_id: str):
    job = ai.JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="That question is no longer running (the terminal restarted). Ask it again.")
    return job


@app.get("/api/ai/history")
def ai_history(src: str):
    return ai.history(src)


@app.get("/api/backfill")
def backfill_progress():
    """How far the historical filings backfill (to 1 January 2020) has got."""
    return backfill.progress()


@app.get("/api/drhp")
def offer_documents(kind: str = "DRHP", limit: int = 100, q: str = ""):
    """Offer documents SEBI has published: DRHP, RHP, FINAL or ALL. With q, a search across
    company names and the read contents (promoters, bankers, objects, risks, sections)."""
    if q.strip():
        out = drhp.search(q[:200], max(1, min(limit, 500)))
        out["coverage"] = drhp.coverage()
        return out
    return drhp.listing(kind.upper(), max(1, min(limit, 500)))


@app.get("/api/drhp/{doc_id}")
async def offer_document(doc_id: str):
    """One offer document with its first-read analysis (fetched and read on first request)."""
    doc = drhp.get(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Unknown offer document")
    analysis, headlines = await asyncio.gather(drhp.analyse(doc_id), news.company(doc["company"]))
    return {"doc": doc, "analysis": analysis, "news": headlines}


@app.get("/api/x/status")
def x_status():
    """Where the X feed stands: live, waiting for credits, capped, and so on."""
    return {**xfeed.status, "social": social.status}


@app.get("/api/news/{symbol}")
async def company_news(symbol: str):
    sym = symbol.upper()
    m = universe.members.get(sym)
    name = m["name"] if m else next((n for s, n in universe.master if s == sym), sym)
    return await news.company(name)


def _watch() -> list[str]:
    return [r[0] for r in nse.db.execute("SELECT symbol FROM watchlist ORDER BY pos").fetchall()]


@app.get("/api/filings")
def get_filings(symbol: str | None = None, feed: str | None = None, watch: bool = False, limit: int = 150, offset: int = 0):
    symbols = [symbol] if symbol else (_watch() if watch else None)
    return filings.query(symbols, feed, max(1, min(limit, 5000)), max(0, offset))


@app.get("/api/filings/search")
def search_filings(q: str = "", limit: int = 200, offset: int = 0):
    """Full-text search over every stored filing. Supports sym:, from:, to: and "quoted phrases"."""
    return filings.search(q[:300], max(1, min(limit, 2000)), max(0, offset))


@app.get("/api/events")
def get_events(symbol: str | None = None):
    watch = set(_watch())
    out = [dict(e, watch=e["symbol"] in watch) for e in filings.events()
           if not symbol or e["symbol"] == symbol.upper()]
    return out[:400]


# ---- personal -------------------------------------------------------------
@app.get("/api/watchlist")
def get_watchlist():
    rows = _watch()
    if not rows and not nse.db.execute("SELECT 1 FROM cache WHERE key = 'wl_init'").fetchone():
        put_watchlist(DEFAULT_WATCHLIST)
        nse.db.execute("REPLACE INTO cache VALUES ('wl_init', ?, '1')", (time.time(),))
        nse.db.commit()
        return DEFAULT_WATCHLIST
    return rows


@app.put("/api/watchlist")
def put_watchlist(symbols: list[str] = Body(...)):
    clean = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))[:60]
    nse.db.execute("DELETE FROM watchlist")
    nse.db.executemany("INSERT INTO watchlist VALUES (?, ?)", [(s, i) for i, s in enumerate(clean)])
    nse.db.commit()
    return clean


@app.get("/api/notes/{symbol}")
def get_note(symbol: str):
    row = nse.db.execute("SELECT body, updated FROM notes WHERE symbol = ?", (symbol.upper(),)).fetchone()
    return {"symbol": symbol.upper(), "body": row[0] if row else "", "updated": row[1] if row else None}


@app.put("/api/notes/{symbol}")
def put_note(symbol: str, body: str = Body(..., embed=True)):
    now = time.time()
    nse.db.execute("REPLACE INTO notes VALUES (?, ?, ?)", (symbol.upper(), body, now))
    nse.db.commit()
    return {"symbol": symbol.upper(), "updated": now}


app.include_router(personal.router)
app.include_router(research.router)
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
