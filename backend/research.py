"""Your research process, built in: the coverage funnel, thesis notes, 2-4-6-8 portfolio
sizing and the review log (after the research-funnel-process method), plus the morning
brief and live Excel links."""
import csv
import io
import json
import re
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import Response

from . import drhp, filings, news, nse, notify, results, universe

router = APIRouter()
nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS funnel (
        symbol TEXT PRIMARY KEY, stage TEXT, sub_industry TEXT, weight REAL, conviction TEXT,
        thesis_line TEXT, key_variable TEXT, exit_trigger TEXT, added REAL, updated REAL);
    CREATE TABLE IF NOT EXISTS thesis (symbol TEXT PRIMARY KEY, body TEXT, updated REAL);
    CREATE TABLE IF NOT EXISTS review_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, symbol TEXT, earning TEXT,
        correction TEXT, kpi TEXT, action TEXT, reason TEXT);
    """
)
nse.db.commit()
STAGES = ["WATCH", "RESEARCH", "OWN", "DROP"]
THESIS_SECTIONS = ["Business model", "Critical variables", "Triggers", "Moat", "Management read", "Risks to track", "Valuation and scenarios"]
CONVICTION = {2: "Starter", 4: "Confirmed", 6: "High", 8: "High", 10: "Exceptional"}


def _f(v):
    return None if v is None else round(v, 1)


def quality(symbol: str) -> dict:
    """Quick quality flags from the latest official quarter (and Yahoo capex if cached)."""
    _, rows = results._rows(symbol, None)
    out = {}
    if rows:
        r = rows[-1]
        out.update(qe=r["qe"], sales_g=_f(r.get("revenue_yoy") if not r["bank"] else r.get("nii_yoy")),
                   ebitda_g=_f(r.get("ebitda_yoy") if not r["bank"] else r.get("ppop_yoy")), pat_g=_f(r.get("pat_yoy")),
                   margin=_f(r.get("ebitda_m")))
        if out.get("sales_g") is not None and out.get("ebitda_g") is not None:
            out["op_leverage"] = out["ebitda_g"] > out["sales_g"]
    fin = nse.cache_get(f"yf:fin3:{symbol}", 30 * 86400)
    if fin:
        row = next((x for x in fin["annual"]["ratios"] if x.get("label") == "Capex / depreciation (x)"), None)
        vals = [v for v in (row or {}).get("values", []) if v is not None]
        if vals:
            out["capex_dep"] = vals[-1]
    return out


# ---------------------------------------------------------------- funnel
@router.get("/api/funnel")
def get_funnel():
    keys = ("symbol", "stage", "sub_industry", "weight", "conviction", "thesis_line", "key_variable", "exit_trigger", "added", "updated")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM funnel ORDER BY stage, symbol").fetchall()]
    px = nse.cache_get("uni:px", 10 * 86400) or {}
    for r in rows:
        m = universe.members.get(r["symbol"]) or {}
        r.update(name=m.get("name") or next((n for s, n in universe.master if s == r["symbol"]), r["symbol"]),
                 sector=m.get("industry", ""), idx=m.get("idx", ""), q=quality(r["symbol"]), px=px.get(r["symbol"]) or {})
    own = [r for r in rows if r["stage"] == "OWN"]
    total_w = sum(r["weight"] or 0 for r in own)
    sectors = {}
    for r in own:
        sectors[r["sector"] or "Other"] = sectors.get(r["sector"] or "Other", 0) + (r["weight"] or 0)
    return {"rows": rows, "own_count": len(own), "own_weight": total_w, "sectors": sectors,
            "stage_counts": {s: sum(1 for r in rows if r["stage"] == s) for s in STAGES}}


@router.put("/api/funnel/{symbol}")
def put_funnel(symbol: str, data: dict = Body(...)):
    sym = symbol.upper()
    cur = nse.db.execute("SELECT stage, weight FROM funnel WHERE symbol = ?", (sym,)).fetchone()
    now = time.time()
    if not cur:
        nse.db.execute("INSERT INTO funnel (symbol, stage, added, updated) VALUES (?, 'WATCH', ?, ?)", (sym, now, now))
    fields = {k: v for k, v in data.items() if k in ("stage", "sub_industry", "weight", "thesis_line", "key_variable", "exit_trigger")}
    if "stage" in fields and fields["stage"] not in STAGES:
        raise HTTPException(400, "Stage must be WATCH, RESEARCH, OWN or DROP")
    if "weight" in fields:
        w = float(fields["weight"] or 0)
        if w not in (0, 2, 4, 6, 8, 10):
            raise HTTPException(400, "Use the 2-4-6-8-10 sizing: weight must be 2, 4, 6, 8 or 10 (0 to clear)")
        fields["weight"] = w or None
        fields["conviction"] = CONVICTION.get(int(w)) if w else None
        if w and "stage" not in fields:
            fields["stage"] = "OWN"
    for k, v in fields.items():
        nse.db.execute(f"UPDATE funnel SET {k} = ?, updated = ? WHERE symbol = ?", (v, now, sym))
    nse.db.commit()
    return get_funnel()


@router.delete("/api/funnel/{symbol}")
def del_funnel(symbol: str):
    nse.db.execute("DELETE FROM funnel WHERE symbol = ?", (symbol.upper(),))
    nse.db.commit()
    return get_funnel()


@router.get("/api/thesis/{symbol}")
def get_thesis(symbol: str):
    sym = symbol.upper()
    row = nse.db.execute("SELECT body, updated FROM thesis WHERE symbol = ?", (sym,)).fetchone()
    body = json.loads(row[0]) if row else {}
    f = nse.db.execute("SELECT stage, weight, conviction, thesis_line, key_variable, exit_trigger FROM funnel WHERE symbol = ?", (sym,)).fetchone()
    log = [dict(zip(("ts", "earning", "correction", "kpi", "action", "reason"), r)) for r in nse.db.execute(
        "SELECT ts, earning, correction, kpi, action, reason FROM review_log WHERE symbol = ? ORDER BY ts DESC LIMIT 30", (sym,)).fetchall()]
    _, rows = results._rows(sym, None)
    return {"symbol": sym, "sections": THESIS_SECTIONS, "body": body, "updated": row[1] if row else None,
            "funnel": dict(zip(("stage", "weight", "conviction", "thesis_line", "key_variable", "exit_trigger"), f)) if f else None,
            "quarters": rows[-6:], "log": log, "q": quality(sym)}


@router.put("/api/thesis/{symbol}")
def put_thesis(symbol: str, body: dict = Body(...)):
    sym = symbol.upper()
    clean = {k: str(v)[:20000] for k, v in body.items() if k in THESIS_SECTIONS}
    nse.db.execute("REPLACE INTO thesis VALUES (?, ?, ?)", (sym, json.dumps(clean), time.time()))
    nse.db.commit()
    return {"ok": True, "updated": time.time()}


@router.post("/api/review")
def add_review(data: dict = Body(...)):
    sym = (data.get("symbol") or "").upper()
    if not sym:
        raise HTTPException(400, "symbol is required")
    nse.db.execute("INSERT INTO review_log (ts, symbol, earning, correction, kpi, action, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (time.time(), sym, data.get("earning", ""), data.get("correction", ""), data.get("kpi", ""), data.get("action", ""), data.get("reason", "")))
    nse.db.commit()
    return {"ok": True}


@router.get("/api/review")
def get_review(limit: int = 200):
    keys = ("id", "ts", "symbol", "earning", "correction", "kpi", "action", "reason")
    return [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM review_log ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()]


# ---------------------------------------------------------------- morning brief
def _followed() -> set:
    return notify._watch()


def brief() -> dict:
    now = datetime.now()
    last_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now < last_close:
        last_close -= timedelta(days=1)
    while last_close.weekday() >= 5:
        last_close -= timedelta(days=1)
    since = last_close.strftime("%Y-%m-%d %H:%M:%S")
    follow = sorted(_followed())
    marks = ",".join("?" * len(follow)) or "''"
    fil = [dict(zip(("feed", "company", "symbol", "summary", "link", "published"), r)) for r in nse.db.execute(
        f"SELECT feed, company, symbol, summary, link, published FROM filings WHERE published >= ? AND symbol IN ({marks}) ORDER BY published DESC LIMIT 60",
        (since, *follow)).fetchall()]
    res = [x for x in results.latest(hours=(now - last_close).total_seconds() / 3600 + 1, limit=400)["items"]]
    res_follow = [x for x in res if x["symbol"] in follow]
    today = now.strftime("%Y-%m-%d")
    evs = [e for e in filings.events() if e["date"] in (today, (now + timedelta(days=1)).strftime("%Y-%m-%d"))]
    offers = [d for d in drhp.listing("ALL", 40)["items"] if not d["backlog"] and d["first_seen"] > last_close.timestamp()]
    soc = [dict(zip(("source", "title", "link", "ts", "tags"), r)) for r in nse.db.execute(
        "SELECT source, title, link, ts, tags FROM news WHERE cat = 'SOC' AND ts > ? ORDER BY ts DESC LIMIT 25", (last_close.timestamp() - 3600,)).fetchall()]
    wnews = [dict(zip(("source", "title", "link", "ts", "tags"), r)) for r in nse.db.execute(
        "SELECT source, title, link, ts, tags FROM news WHERE tags != '' AND ts > ? ORDER BY ts DESC LIMIT 400", (now.timestamp() - 18 * 3600,)).fetchall()]
    wnews = [n for n in wnews if set(n["tags"].split(",")) & set(follow)][:25]
    return {"generated": now.strftime("%d %b %Y %H:%M"), "since": since, "followed": follow,
            "filings": fil, "results_followed": res_follow, "results_count": len(res),
            "results_top": sorted([x for x in res if x.get("pat_yoy") is not None], key=lambda x: -abs(x["pat_yoy"]))[:12],
            "events": evs[:60], "offers": offers, "social": soc, "news": wnews}


def _nse_cached(tool: str, args: dict):
    return nse.cache_get(tool + ":" + json.dumps(args, sort_keys=True), 3 * 86400)


def brief_text() -> str:
    """The detailed morning brief as Telegram HTML (split into several messages when sent)."""
    from . import concalls
    from .notify import bp, fq, h, inr, pct
    b = brief()
    follow = set(b["followed"])
    now = datetime.now()
    out = [f"<b>MORNING BRIEF | {now.strftime('%a %d %b %Y, %H:%M')}</b>\nCovering everything since the last close ({b['since'][:16]}). "
           f"Your names: {len(follow)} (watchlist, portfolio, research funnel)."]

    # 1. markets
    cues = nse.cache_get("yf:cues", 3 * 86400) or []
    if cues:
        rows = [f"{c['label']:<11}{inr(c['last'], 2):>12}{pct(c['chg'], 2):>9}" for c in cues]
        out.append("<b>1. MARKETS</b> (last close / latest)\n<pre>" + "\n".join(rows) + "</pre>")
    snap = _nse_cached("get_index_snapshot", {"date": "today", "filter": ""}) or {}
    want = ["Nifty 50", "Nifty Next 50", "Nifty Midcap 100", "Nifty Smallcap 100", "Nifty Bank", "Nifty IT", "Nifty Auto", "Nifty Pharma",
            "Nifty FMCG", "Nifty Metal", "Nifty Realty", "Nifty Energy", "Nifty PSU Bank"]
    idx = {i["indexName"].lower(): i for i in snap.get("indices", [])}
    rows = [f"{n:<19}{inr(idx[n.lower()]['close'], 0):>9}{pct(idx[n.lower()]['pctChange'], 2):>9}{(idx[n.lower()].get('pe') or 0):>6.1f}"
            for n in want if n.lower() in idx]
    if rows:
        out.append(f"<b>Indian indices</b> (NSE close {h(snap.get('date', ''))}; last column P/E)\n<pre>" + "\n".join(rows) + "</pre>")
    br = _nse_cached("get_market_breadth", {"date": now.date().isoformat()}) or {}
    movers = _nse_cached("get_index_movers", {"date": "today", "n": 25, "period": "1D", "scope": "equity"}) or {}
    extra = []
    if br.get("advances") is not None:
        extra.append(f"Breadth: {br['advances']} advances, {br['declines']} declines (A/D {br.get('ad_ratio')}).")
    if movers.get("gainers"):
        extra.append("Strongest sectors: " + ", ".join(f"{h(m['index'])} {pct(m['return_pct'])}" for m in movers["gainers"][:4]) + ".")
        extra.append("Weakest sectors: " + ", ".join(f"{h(m['index'])} {pct(m['return_pct'])}" for m in movers["losers"][:4]) + ".")
    if extra:
        out.append("\n".join(extra))

    # 2. your names
    px = nse.cache_get("uni:px", 10 * 86400) or {}
    names = sorted(follow, key=lambda x: -(px.get(x, {}).get("chg") or 0))
    rows = [f"{s_:<11}{inr(px[s_]['last'], 1):>10}{pct(px[s_].get('chg')):>8}{pct(px[s_].get('r1w')):>8}{pct(px[s_].get('r1m')):>8}{pct(px[s_].get('from_hi')):>8}"
            for s_ in names if s_ in px]
    if rows:
        out.append("<b>2. YOUR NAMES</b> (last close)\n<pre>" + f"{'':11}{'Last':>10}{'1D':>8}{'1W':>8}{'1M':>8}{'Fr52wH':>8}\n" + "\n".join(rows) + "</pre>")
    hold = nse.db.execute("SELECT symbol, qty, cost FROM holdings").fetchall()
    if hold:
        val = sum(q * px.get(s_, {}).get("last", c) for s_, q, c in hold)
        inv = sum(q * c for s_, q, c in hold)
        day = sum(q * px[s_]["last"] * (1 - 1 / (1 + px[s_]["chg"] / 100)) for s_, q, c in hold if s_ in px and px[s_].get("chg") is not None)
        out.append(f"Portfolio: value Rs {inr(val)}, gain Rs {inr(val - inv)} ({pct((val / inv - 1) * 100 if inv else None)}), last session Rs {inr(day)}.")

    # 3. results on your names
    res_f = b["results_followed"]
    if res_f:
        parts = ["<b>3. RESULTS ON YOUR NAMES</b>"]
        from .notify import result_text
        for r in res_f[:8]:
            t = result_text(r["symbol"], r["qe"])
            if t:
                parts.append(t)
        out.append("\n\n".join(parts))
    else:
        out.append("<b>3. RESULTS ON YOUR NAMES</b>\nNone of your names reported since the last close.")

    # 4. results across the market
    allr = [x for x in results.latest(hours=(now - datetime.strptime(b["since"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600 + 1, limit=600)["items"]
            if (x.get("revenue") or 0) >= 100 and x.get("pat_yoy") is not None]
    if allr:
        def line(x):
            g = x.get("nii_yoy") if x.get("bank") else x.get("revenue_yoy")
            return f"{x['symbol'][:11]:<11}{pct(g, 0):>7}{pct(x.get('pat_yoy'), 0):>8}{bp(x.get('ebitda_m_yoy_bps')):>8}"
        ranked = sorted(allr, key=lambda x: -x["pat_yoy"])
        if len(ranked) > 12:
            body = ("BEST PROFIT GROWTH (YoY)\n" + "\n".join(line(x) for x in ranked[:6])
                    + "\nWORST\n" + "\n".join(line(x) for x in ranked[-6:][::-1]))
        else:            # a light day: one ranked list rather than overlapping best/worst
            body = "BY PROFIT GROWTH (YoY)\n" + "\n".join(line(x) for x in ranked)
        out.append(f"<b>4. RESULTS ACROSS THE MARKET</b> ({b['results_count']} companies filed; below: revenue over Rs 100 Cr; YoY growth and margin change)\n<pre>"
                   + f"{'':11}{'Rev':>7}{'PAT':>8}{'Margin':>8}\n" + body + "</pre>")

    # 5. filings on your names
    fil = b["filings"]
    if fil:
        rows = []
        for f_ in fil[:20]:
            text = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", f_["summary"].replace(" | ", " - "), flags=re.I)
            rows.append(f"- {f_['published'][11:16]} <b>{h(f_['symbol'])}</b>: {h(text[:170])}")
        out.append(f"<b>5. FILINGS ON YOUR NAMES</b> ({len(fil)} since close)\n" + "\n".join(rows))
    else:
        out.append("<b>5. FILINGS ON YOUR NAMES</b>\nNone since the last close.")

    # 6. today and tomorrow
    ev = b["events"]
    mine = [e for e in ev if e["symbol"] in follow]
    others = [e for e in ev if e["symbol"] not in follow and e["kind"] != "Ex-date" and e["symbol"] in universe.members]
    exd = [e for e in ev if e["kind"] == "Ex-date" and e["symbol"] in universe.members and e["symbol"] not in follow]
    rows = [f"- {e['date'][5:]} <b>{h(e['symbol'])}</b> {h(e['kind'])}: {h(e['what'][:110])}" for e in mine[:10]]
    if others:
        rows.append("Nifty 500 board meetings: " + ", ".join(f"{h(e['symbol'])} ({e['date'][8:]})" for e in others[:25]))
    if exd:
        rows.append("Nifty 500 ex-dates: " + ", ".join(f"{h(e['symbol'])} ({h(e['what'][:28])})" for e in exd[:15]))
    out.append("<b>6. TODAY AND TOMORROW</b>\n" + ("\n".join(rows) if rows else "Nothing scheduled that the terminal has recorded."))

    # 7. concalls
    calls = [c for c in concalls.upcoming(days=1)]
    if calls:
        mine_c = [c for c in calls if c["follow"]]
        rows = [f"- {c['date'][5:]} <b>{h(c['symbol'] or c['company'])}</b>" for c in (mine_c + [c for c in calls if not c["follow"]])[:20]]
        out.append(f"<b>7. CONCALLS TODAY AND TOMORROW</b> ({len(calls)}; your names first)\n" + "\n".join(rows))

    # 8. SEBI
    if b["offers"]:
        out.append("<b>8. NEW ON SEBI</b>\n" + "\n".join(f"- {h(d['company'])}: {h(d['doc_type'])}" for d in b["offers"][:10]))

    # 9. price alerts
    hits = nse.db.execute("SELECT symbol, op, level, hit_px FROM alerts WHERE hit_ts > ?",
                          (datetime.strptime(b["since"], "%Y-%m-%d %H:%M:%S").timestamp(),)).fetchall()
    active = nse.db.execute("SELECT COUNT(*) FROM alerts WHERE hit_ts IS NULL").fetchone()[0]
    if hits or active:
        rows = [f"- {h(s_)} {'rose above' if op == '>' else 'fell below'} {inr(lv, 2)} (at {inr(hp, 2)})" for s_, op, lv, hp in hits]
        out.append("<b>9. PRICE ALERTS</b>\n" + ("\n".join(rows) + "\n" if rows else "None triggered since the close.\n") + f"{active} alerts still watching.")

    # 10. social and news
    if b["social"]:
        out.append("<b>10. REDBOX AND WALTER BLOOMBERG</b> (since close)\n" + "\n".join(
            f"- {datetime.fromtimestamp(x['ts']).strftime('%H:%M')} {h(x['title'][:190])}" for x in b["social"][:12]))
    if b["news"]:
        out.append("<b>11. YOUR NAMES IN THE NEWS</b>\n" + "\n".join(
            f"- <b>{h(x['tags'].split(',')[0])}</b> {h(x['title'][:170])} ({h(x['source'])})" for x in b["news"][:12]))
    out.append("Full detail: type BRIEF in the terminal.")
    return "\n\n".join(out)


@router.get("/api/brief")
def get_brief():
    return brief()


async def brief_forever():
    """Weekdays at 08:45: send the brief to your phone (if Telegram is set up)."""
    import asyncio
    while True:
        now = datetime.now()
        if now.weekday() < 5 and now.hour == 8 and now.minute == 45 and nse.cache_get("brief:sent:" + now.strftime("%Y%m%d"), 86400) is None:
            nse.cache_put("brief:sent:" + now.strftime("%Y%m%d"), 1)
            if notify.settings().get("brief"):
                try:
                    notify.send(brief_text(), html=True)
                except Exception:
                    pass
        await asyncio.sleep(30)


# ---------------------------------------------------------------- Excel: CSV links for Power Query
def _csv(rows: list[dict], cols: list[str] | None = None) -> Response:
    buf = io.StringIO()
    cols = cols or (list(rows[0].keys()) if rows else ["empty"])
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8")


def _quotes(symbols: list[str]) -> list[dict]:
    px = nse.cache_get("uni:px", 10 * 86400) or {}
    fund = nse.cache_get("uni:fund", 30 * 86400) or {}
    out = []
    for s in symbols:
        r = {"symbol": s, **(px.get(s) or {}), **{k: v for k, v in (fund.get(s) or {}).items() if k != "ts"}}
        out.append(r)
    return out


QCOLS = ["symbol", "last", "chg", "r1w", "r1m", "r3m", "r6m", "r1y", "hi52", "lo52", "from_hi", "mcap", "pe", "fpe", "pb", "ev_ebitda", "roe", "de", "opm", "npm", "rev_g", "eps_g", "dy", "date"]


@router.get("/x/watchlist.csv")
def x_watchlist():
    return _csv(_quotes([r[0] for r in nse.db.execute("SELECT symbol FROM watchlist ORDER BY pos").fetchall()]), QCOLS)


@router.get("/x/quotes.csv")
def x_quotes(symbols: str):
    return _csv(_quotes([s.strip().upper() for s in symbols.split(",") if s.strip()][:500]), QCOLS)


@router.get("/x/universe.csv")
def x_universe():
    return _csv(universe.rows(), ["symbol", "name", "industry", "idx"] + QCOLS[1:])


@router.get("/x/portfolio.csv")
def x_portfolio():
    hold = [dict(zip(("symbol", "qty", "cost"), r)) for r in nse.db.execute("SELECT symbol, qty, cost FROM holdings").fetchall()]
    q = {r["symbol"]: r for r in _quotes([h["symbol"] for h in hold])}
    for h in hold:
        last = (q.get(h["symbol"]) or {}).get("last")
        h.update(last=last, value=last * h["qty"] if last else None, invested=h["cost"] * h["qty"],
                 pnl=(last - h["cost"]) * h["qty"] if last else None)
    return _csv(hold, ["symbol", "qty", "cost", "last", "invested", "value", "pnl"])


@router.get("/x/funnel.csv")
def x_funnel():
    rows = get_funnel()["rows"]
    for r in rows:
        r.update({f"q_{k}": v for k, v in r.pop("q").items()})
        r.pop("px", None)
    return _csv(rows, ["symbol", "name", "sector", "stage", "weight", "conviction", "thesis_line", "key_variable", "exit_trigger",
                       "q_qe", "q_sales_g", "q_ebitda_g", "q_pat_g", "q_margin", "q_op_leverage", "q_capex_dep"])


@router.get("/x/results/{symbol}.csv")
async def x_results(symbol: str):
    await results.ensure_history(symbol.upper())
    rows = results.company(symbol.upper())["rows"]
    return _csv(rows, ["qe", "revenue", "revenue_yoy", "revenue_qoq", "other_income", "ebitda", "ebitda_m", "ebitda_yoy", "finance", "dep",
                       "exceptional", "pbt", "tax", "pat", "pat_yoy", "pat_qoq", "eps", "eps_yoy", "nii", "nii_yoy", "ppop", "provisions", "filed", "url"])


@router.get("/x/financials/{symbol}.csv")
async def x_financials(symbol: str, kind: str = "income"):
    from . import financials as fin_mod
    d = await fin_mod.financials(symbol.upper())
    A = d["annual"]
    rows = [dict(line=r["label"], **{p: v for p, v in zip(A["periods"], r["values"])}) for r in A.get(kind, []) if not r.get("head")]
    return _csv(rows, ["line"] + A["periods"])


@router.get("/x/filings/{symbol}.csv")
def x_filings(symbol: str):
    rows = filings.query([symbol.upper()], None, 2000)["items"]
    return _csv(rows, ["published", "feed", "company", "symbol", "summary", "link"])
