"""The scheduled Telegram messages, laid out as the laptop's (research.brief_text, resday, wrap, weekly), built from what
the GitHub job can see: Yahoo prices, NSE's index list and event calendar, and the log of events the 15-minute checks
alerted on (cloud/state.json, 8 days).

    brief    weekdays 08:45 IST: results-day preview for your names, then the morning brief
    wrap     weekdays 16:15 IST: the evening wrap
    weekly   Saturdays 10:00 IST: the weekly digest

What the laptop shows and GitHub cannot: market-wide quarterly result tables, concalls, news and social feeds, and
idea scores. Those sections are left out rather than filled with guesses."""
from datetime import datetime, timedelta

import core
from core import now_ist, today

NSE = "https://www.nseindia.com"
CUES = [("S&P 500", "^GSPC"), ("Nasdaq", "^IXIC"), ("Dow", "^DJI"), ("Nikkei", "^N225"), ("Hang Seng", "^HSI"),
        ("Brent", "BZ=F"), ("Gold", "GC=F"), ("USD/INR", "INR=X"), ("US 10Y", "^TNX")]
INDICES = ["NIFTY 50", "NIFTY NEXT 50", "NIFTY MIDCAP 100", "NIFTY SMALLCAP 100", "NIFTY BANK", "NIFTY IT", "NIFTY AUTO", "NIFTY PHARMA",
           "NIFTY FMCG", "NIFTY METAL", "NIFTY REALTY", "NIFTY ENERGY", "NIFTY PSU BANK"]


def _name(index: str) -> str:
    """'NIFTY PSU BANK' -> 'Nifty PSU Bank'."""
    keep = {"IT", "PSU", "FMCG", "MNC", "CPSE", "PSE", "REITS", "SME", "EV"}
    return " ".join(w if w in keep else w.capitalize() for w in index.split())


def _fmt():
    from backend import notify
    return notify.h, notify.inr, notify.pct


def history(symbols, yahoo_names: bool = False) -> dict:
    """symbol -> last, chg (1D), r1w, r1m, from_hi (52-week high), date; from a year of Yahoo daily closes."""
    import pandas as pd
    import yfinance as yf
    syms = sorted({s for s in symbols if s})
    if not syms:
        return {}
    tick = syms if yahoo_names else [s + ".NS" for s in syms]
    df = yf.download(tick, period="1y", interval="1d", auto_adjust=False, progress=False, threads=True, group_by="ticker")
    multi = isinstance(df.columns, pd.MultiIndex)
    out = {}
    for s, t in zip(syms, tick):
        try:
            c = (df[t] if multi else df)["Close"].dropna()
            if len(c) < 2:
                continue
            last = float(c.iloc[-1])

            def ret(n):
                return (last / float(c.iloc[-1 - n]) - 1) * 100 if len(c) > n else None
            out[s] = {"last": last, "chg": ret(1), "r1w": ret(5), "r1m": ret(21), "from_hi": (last / float(c.max()) - 1) * 100,
                      "date": c.index[-1].strftime("%Y-%m-%d")}
        except Exception:
            continue
    return out


def _events(st: dict, since: float, kinds=None) -> list[dict]:
    return [e for e in st.get("log", []) if e["t"] >= since and (kinds is None or e["k"] in kinds)]


def _last_close() -> datetime:
    now = now_ist()
    close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now < close:
        close -= timedelta(days=1)
    while close.weekday() >= 5:
        close -= timedelta(days=1)
    return close


def _who(e: dict) -> str:
    return e.get("sym") or (e.get("co") or "")[:30]


def _size(e: dict) -> str:
    h, inr, _ = _fmt()
    if not e.get("value_cr"):
        return " (value not stated)"
    return f": Rs {inr(e['value_cr'], 0)} cr" + (f", {e['ratio']:.0f}% of annual revenue" if e.get("ratio") else "")


def _names_table(watch, px, cols=("1D", "1W", "1M", "Fr52wH")) -> str | None:
    h, inr, pct = _fmt()
    key = {"1D": "chg", "1W": "r1w", "1M": "r1m", "Fr52wH": "from_hi"}
    names = sorted((s for s in watch if s in px), key=lambda s: -(px[s].get(key[cols[0]]) or -999))
    if not names:
        return None
    head = f"{'':11}{'Last':>10}" + "".join(f"{c:>8}" for c in cols)
    rows = [f"{s[:11]:<11}{inr(px[s]['last'], 1):>10}" + "".join(f"{pct(px[s].get(key[c])):>8}" for c in cols) for s in names]
    return "<pre>" + h(head + "\n" + "\n".join(rows)) + "</pre>"


def _portfolio(private: dict, px: dict) -> str | None:
    _, inr, pct = _fmt()
    hold = [(r["symbol"], r.get("qty") or 0, r.get("cost") or 0) for r in private.get("holdings", []) if r.get("symbol")]
    if not hold:
        return None
    val = sum(q * (px.get(s, {}).get("last") or c) for s, q, c in hold)
    inv = sum(q * c for s, q, c in hold)
    day = sum(q * px[s]["last"] * (1 - 1 / (1 + px[s]["chg"] / 100)) for s, q, c in hold if s in px and px[s].get("chg") is not None)
    return (f"Portfolio: value Rs {inr(val)}, gain Rs {inr(val - inv)} ({pct((val / inv - 1) * 100 if inv else None)}), "
            f"last session Rs {inr(day)}.")


def _nse(c, path: str, **params):
    r = c.get(NSE + path, params=params or None)
    r.raise_for_status()
    return r.json()


# ---- results day --------------------------------------------------------------------------------------------------------
def _bar(sym: str) -> dict | None:
    """Last year's quarter grown at the company's own recent pace, as season.bar does, from Yahoo's five quarters."""
    import yfinance as yf
    q = yf.Ticker(sym + ".NS").quarterly_income_stmt
    if q is None or q.empty or len(q.columns) < 5:
        return None

    def row(*names):
        for n in names:
            if n in q.index:
                return [float(v) / 1e7 if v == v else None for v in q.loc[n].tolist()]
        return None
    rev, pat, ebitda = row("Total Revenue", "Operating Revenue"), row("Net Income", "Net Income Common Stockholders"), row("EBITDA", "Normalized EBITDA")
    out = {"quarter_after": q.columns[0].strftime("%Y-%m-%d")}
    for name, r in (("revenue", rev), ("pat", pat)):
        if r and r[0] and r[3] and r[4] and r[4] > 0:          # r[3] is the year-ago quarter of the coming one; r[0] vs r[4] the pace
            pace = (r[0] / r[4] - 1) * 100
            out.update({f"{name}_year_ago": r[3], f"{name}_trend_yoy": pace, f"{name}_bar": r[3] * (1 + pace / 100)})
    if ebitda and rev and rev[0]:
        out["ebitda_m_last"] = ebitda[0] / rev[0] * 100 if ebitda[0] is not None else None
        out["ebitda_m_year_ago"] = ebitda[3] / rev[3] * 100 if ebitda[3] is not None and rev[3] else None
    return out if len(out) > 1 else None


def resday_text(c, watch: set) -> str | None:
    h, inr, pct = _fmt()
    day = now_ist().strftime("%d-%b-%Y")
    evs = [e for e in _nse(c, "/api/event-calendar") if e.get("date") == day and e.get("symbol") in watch
           and "result" in (e.get("purpose") or "").lower()]
    if not evs:
        return None
    out = [f"<b>RESULTS TODAY | {now_ist():%a %d %b}</b>"]
    for e in evs:
        sym = e["symbol"]
        try:
            b = _bar(sym)
        except Exception:
            b = None
        if not b:
            out.append(f"<b>{h(sym)}</b>: board meets today (no filed history to set a bar)")
            continue
        lines = [f"<b>{h(sym)}</b> reports today"]
        if b.get("revenue_bar") is not None:
            lines.append(f"Revenue bar Rs {inr(b['revenue_bar'])} cr (year-ago Rs {inr(b['revenue_year_ago'])} cr, recent pace {pct(b['revenue_trend_yoy'])} YoY)")
        if b.get("pat_bar") is not None:
            lines.append(f"PAT bar Rs {inr(b['pat_bar'])} cr (year-ago Rs {inr(b['pat_year_ago'])} cr, recent pace {pct(b['pat_trend_yoy'])})")
        if b.get("ebitda_m_last") is not None:
            lines.append(f"EBITDA margin last quarter {b['ebitda_m_last']:.1f}%, year-ago quarter "
                         + (f"{b['ebitda_m_year_ago']:.1f}%" if b.get("ebitda_m_year_ago") is not None else "n/a"))
        out.append("\n".join(lines))
    out.append("<i>Bars from Yahoo's quarterly figures. The filing itself comes through the 15-minute checks.</i>")
    return "\n\n".join(out)


# ---- morning brief ----------------------------------------------------------------------------------------------------------
def brief_text(c, st: dict, private: dict, watch: set) -> str:
    h, inr, pct = _fmt()
    close = _last_close()
    since = close.timestamp()
    now = now_ist()
    out = [f"<b>MORNING BRIEF | {now.strftime('%a %d %b %Y, %H:%M')}</b>\nCovering everything since the last close "
           f"({close.strftime('%Y-%m-%d %H:%M')}). Your names: {len(watch)} (watchlist, portfolio, research funnel)."]

    # 1. markets
    try:
        cues = history([t for _, t in CUES], yahoo_names=True)
        rows = [f"{label:<11}{inr(cues[t]['last'], 2):>12}{pct(cues[t]['chg'], 2):>9}" for label, t in CUES if t in cues]
        if rows:
            out.append("<b>1. MARKETS</b> (last close / latest)\n<pre>" + h("\n".join(rows)) + "</pre>")
    except Exception as exc:
        print(f"Cues failed: {type(exc).__name__}")
    try:
        d = _nse(c, "/api/allIndices")
        idx = {i["index"]: i for i in d.get("data", [])}
        rows = [f"{_name(n):<19}{inr(idx[n]['last'], 0):>9}"
                f"{pct(idx[n]['percentChange'], 2):>9}{float(idx[n].get('pe') or 0):>6.1f}" for n in INDICES if n in idx]
        if rows:
            out.append(f"<b>Indian indices</b> (NSE close {h(d.get('timestamp', '')[:11])}; last column P/E)\n<pre>" + h("\n".join(rows)) + "</pre>")
        sect = sorted((i for i in d.get("data", []) if i.get("indexSymbol", "").startswith("NIFTY") and i.get("key") == "SECTORAL INDICES"),
                      key=lambda i: -(i.get("percentChange") or 0))
        extra = []
        n500 = idx.get("NIFTY 500") or {}
        if n500.get("advances") is not None:
            adv, dec = int(n500["advances"]), int(n500["declines"])
            extra.append(f"Nifty 500 breadth: {adv} advances, {dec} declines (A/D {adv / dec if dec else 0:.2f}).")
        if len(sect) >= 8:
            extra.append("Strongest sectors: " + ", ".join(f"{h(_name(i['index']))} {pct(i['percentChange'])}" for i in sect[:4]) + ".")
            extra.append("Weakest sectors: " + ", ".join(f"{h(_name(i['index']))} {pct(i['percentChange'])}" for i in sect[-4:][::-1]) + ".")
        if extra:
            out.append("\n".join(extra))
    except Exception as exc:
        print(f"Indices failed: {type(exc).__name__}")

    # 2. your names
    px = history(watch)
    table = _names_table(watch, px)
    if table:
        out.append("<b>2. YOUR NAMES</b> (last close)\n" + table)
    port = _portfolio(private, px)
    if port:
        out.append(port)

    # 3. filings on your names
    fil = sorted(_events(st, since, ("filing",)), key=lambda e: e.get("pub", ""), reverse=True)
    if fil:
        import re
        rows = []
        for f in fil[:20]:
            text = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", f["text"].replace(" | ", " - "), flags=re.I)
            rows.append(f"- {f.get('pub', '')[11:16]} <b>{h(f['sym'])}</b>: {h(text[:170])}")
        out.append(f"<b>3. FILINGS ON YOUR NAMES</b> ({len(fil)} since close)\n" + "\n".join(rows))
    else:
        out.append("<b>3. FILINGS ON YOUR NAMES</b>\nNone since the last close.")

    # 4. what happened across the market since the close
    evs = _events(st, since)
    orders = sorted((e for e in evs if e["k"] in ("order", "mou") and e.get("value_cr")), key=lambda e: (-(e.get("ratio") or 0), -e["value_cr"]))
    rows = [f"- {h(_who(e))} ({'MoU' if e['k'] == 'mou' else 'order'}){h(_size(e))}" for e in orders[:6]]
    rows += [f"- {h(_who(e))}: {h(e.get('label'))}" for e in evs if e["k"] == "flag" and e.get("sev") == "HIGH"][:6]
    rows += [f"- {h(e['sym'])}: {h((e.get('person') or '')[:34])} bought Rs {inr((e.get('value') or 0) / 1e7, 2)} cr"
             for e in evs if e["k"] == "insider" and e.get("buy")][:6]
    if rows:
        out.append("<b>4. SINCE THE CLOSE</b> (order wins, serious red flags, promoter buying)\n" + "\n".join(rows))

    # 5. today and tomorrow
    try:
        days = {now.strftime("%d-%b-%Y"), (now + timedelta(days=1)).strftime("%d-%b-%Y")}
        cal = [e for e in _nse(c, "/api/event-calendar") if e.get("date") in days]
        from backend import universe
        mine = [e for e in cal if e.get("symbol") in watch]
        others = [e for e in cal if e.get("symbol") not in watch and e.get("symbol") in universe.members]
        rows = [f"- {h(e['date'][:6])} <b>{h(e['symbol'])}</b> {h(e.get('purpose', ''))}: {h((e.get('bm_desc') or '')[:110])}" for e in mine[:10]]
        if others:
            rows.append("Nifty 500 board meetings: " + ", ".join(f"{h(e['symbol'])} ({h(e['date'][:2])})" for e in others[:25]))
        out.append("<b>5. TODAY AND TOMORROW</b>\n" + ("\n".join(rows) if rows else "No board meetings on your names or the Nifty 500."))
    except Exception as exc:
        print(f"Event calendar failed: {type(exc).__name__}")

    # 6. SEBI
    offers = _events(st, since, ("offer",))
    if offers:
        out.append("<b>6. NEW ON SEBI</b>\n" + "\n".join(f"- {h(e['co'])}: {h(e['doc'])}" for e in offers[:10]))

    # 7. price alerts
    hits = _events(st, since, ("price",))
    active = sum(1 for a in private.get("alerts", []) if not a.get("hit_ts"))
    if hits or active:
        rows = [f"- {h(e['sym'])} {'rose above' if e['op'] == '>' else 'fell below'} {inr(e['level'], 2)} (at {inr(e['price'], 2)})" for e in hits]
        out.append("<b>7. PRICE ALERTS</b>\n" + ("\n".join(rows) + "\n" if rows else "None triggered since the close.\n") + f"{active} alerts still watching.")
    out.append("<i>Sent from GitHub. Market-wide result tables, concalls and news need the laptop terminal.</i>")
    return "\n\n".join(out)


# ---- evening wrap -------------------------------------------------------------------------------------------------------------
def wrap_text(c, st: dict, watch: set) -> str:
    h, inr, pct = _fmt()
    out = [f"<b>EVENING WRAP | {now_ist().strftime('%a %d %b %Y')}</b>"]
    try:
        idx = history(["^NSEI", "^BSESN", "^NSEBANK"], yahoo_names=True)
        rows = [f"{n:12}{inr(idx[t]['last'], 2):>11}{pct(idx[t]['chg']):>9}" for n, t in (("Nifty 50", "^NSEI"), ("Sensex", "^BSESN"), ("Nifty Bank", "^NSEBANK"))
                if t in idx and idx[t]["date"] == today()]
        if rows:
            out.append("<b>Market</b>\n<pre>" + h("\n".join(rows)) + "</pre>")
    except Exception:
        pass
    px = history(watch)
    rows = [f"{s:12}{inr(px[s]['last'], 2):>11}{pct(px[s].get('chg')):>9}" for s in sorted(watch) if s in px]
    if rows:
        out.append("<b>Your names</b>\n<pre>" + h("\n".join(rows)) + "</pre>")

    day = [e for e in st.get("log", []) if e["day"] == today()]

    def section(title, rows, fmt):
        if rows:
            out.append(f"<b>{title}</b>\n" + "\n".join(fmt(r) for r in rows))

    section("Red flags today (your names)", [e for e in day if e["k"] == "flag" and e.get("sym") in watch],
            lambda e: f"- {h(e['sym'])}: {h(e.get('label'))} ({h(e.get('sev'))})")
    section("Insider trades disclosed today (your names)", [e for e in day if e["k"] == "insider" and e.get("sym") in watch],
            lambda e: f"- {h(e['sym'])}: {h(e.get('person'))} ({h(e.get('cat'))}) {h(e.get('side'))} Rs {inr((e.get('value') or 0) / 1e7, 2)} cr")
    section("Bulk and block deals today (your names)", [e for e in day if e["k"] == "deal"],
            lambda e: f"- {h(e['sym'])}: {h(e.get('client'))} {h((e.get('side') or '').lower())} Rs {inr((e.get('qty') or 0) * (e.get('price') or 0) / 1e7, 1)} cr")
    section("Management changes today (your names)", [e for e in day if e["k"] == "mgmt"],
            lambda e: f"- {h(e['sym'])}: {h(e.get('role'))} {'appointed' if e.get('action') == 'IN' else 'left' if e.get('action') == 'OUT' else 'changed'}"
                      + (f" ({h(e['person'])})" if e.get("person") else ""))
    section("Biggest order wins and MoUs today",
            sorted((e for e in day if e["k"] in ("order", "mou") and e.get("value_cr")), key=lambda e: (-(e.get("ratio") or 0), -e["value_cr"]))[:8],
            lambda e: f"- {h(_who(e))} ({'MoU' if e['k'] == 'mou' else 'order'}): Rs {inr(e['value_cr'], 0)} cr"
                      + (f", {e['ratio']:.0f}% of annual revenue" if e.get("ratio") else ""))
    section("Promoter and director buying disclosed today",
            sorted((e for e in day if e["k"] == "insider" and e.get("buy") and (e.get("value") or 0) > 0), key=lambda e: -e["value"])[:6],
            lambda e: f"- {h(e['sym'])}: {h((e.get('person') or '')[:40])} Rs {inr(e['value'] / 1e7, 2)} cr")
    section("Serious red flags today", [e for e in day if e["k"] == "flag" and e.get("sev") == "HIGH"][:10],
            lambda e: f"- {h(_who(e))}: {h(e.get('label'))}")
    section("Fund raising today", [e for e in day if e["k"] == "funding" and e.get("kind")][:8],
            lambda e: f"- {h(_who(e))}: {h(e['kind'])} {h(e.get('stage'))}" + (f", Rs {inr(e['amount_cr'], 0)} cr" if e.get("amount_cr") else "")
                      + (f", {e['dilution']:.1f}% dilution" if e.get("dilution") else ""))
    if len(out) <= 3 and not day:
        out.append("A quiet day: nothing filed on your names.")
    out.append(f"<i>Sent from GitHub. Last check {h(st.get('last_check', 'not yet'))}.</i>")
    return "\n\n".join(out)


# ---- weekly digest -------------------------------------------------------------------------------------------------------------
def weekly_text(st: dict, watch: set) -> str:
    h, inr, pct = _fmt()
    out = [f"<b>WEEKLY DIGEST | week to {now_ist().strftime('%d %b %Y')}</b>"]
    px = history(watch)
    table = _names_table(watch, px, cols=("1W", "1M"))
    if table:
        out.append("<b>Your names</b> (week, month)\n" + table)
    wk = _events(st, now_ist().timestamp() - 7 * 86400)

    def section(title, rows, fmt):
        if rows:
            out.append(f"<b>{title}</b>\n" + "\n".join(fmt(r) for r in rows))

    section("Red flags (your names)", [e for e in wk if e["k"] == "flag" and e.get("sym") in watch][-10:][::-1],
            lambda e: f"- {h(e['sym'])}: {h(e.get('label'))} ({h(e.get('sev'))})")
    section("Orders, capex and acquisitions (your names)", [e for e in wk if e["k"] in ("order", "mou", "growth") and e.get("sym") in watch],
            lambda e: f"- {h(e['sym'])}: {h(e.get('what') or ('MoU' if e['k'] == 'mou' else 'Order'))}{h(_size(e))}")
    section("Insider trades (your names)", sorted((e for e in wk if e["k"] == "insider" and e.get("sym") in watch), key=lambda e: -(e.get("value") or 0))[:8],
            lambda e: f"- {h(e['sym'])}: {h((e.get('person') or '')[:34])} ({h(e.get('cat'))}) {h(e.get('side'))} Rs {inr((e.get('value') or 0) / 1e7, 2)} cr")
    section("Management changes (your names)", [e for e in wk if e["k"] == "mgmt"][:8],
            lambda e: f"- {h(e['sym'])}: {h(e.get('role'))} {'appointed' if e.get('action') == 'IN' else 'left' if e.get('action') == 'OUT' else 'changed'}"
                      + (f" ({h(e['person'])})" if e.get("person") else ""))
    best, seen = [], set()
    for e in sorted((e for e in wk if e["k"] == "order" and e.get("value_cr")), key=lambda e: (-(e.get("ratio") or 0), -e["value_cr"])):
        if (_who(e), e["value_cr"]) not in seen:
            seen.add((_who(e), e["value_cr"]))
            best.append(e)
    section("Biggest order wins of the week", best[:8],
            lambda e: f"- {h(_who(e))}: Rs {inr(e['value_cr'], 0)} cr" + (f", {e['ratio']:.0f}% of annual revenue" if e.get("ratio") else ""))
    section("Capex and acquisitions of the week",
            sorted((e for e in wk if e["k"] == "growth"), key=lambda e: (-(e.get("ratio") or 0), -(e.get("value_cr") or 0)))[:8],
            lambda e: f"- {h(_who(e))}: {h(e.get('what'))}" + (f", Rs {inr(e['value_cr'], 0)} cr" if e.get("value_cr") else "")
                      + (f" ({e['ratio']:.0f}% of revenue)" if e.get("ratio") else ""))
    buys = {}
    for e in wk:
        if e["k"] == "insider" and e.get("buy") and (e.get("value") or 0) > 0:
            buys[e["sym"]] = buys.get(e["sym"], 0) + e["value"]
    section("Promoter and director buying of the week", sorted(buys.items(), key=lambda x: -x[1])[:8],
            lambda r: f"- {h(r[0])}: Rs {inr(r[1] / 1e7, 2)} cr")
    out.append("<i>Sent from GitHub. Result verdicts and idea scores need the laptop terminal.</i>")
    return "\n\n".join(out)


# ---- the jobs ---------------------------------------------------------------------------------------------------------------------
def run(job: str) -> int:
    from backend import notify
    st = core.load_state()
    mark = f"{job}_sent"
    if st.get(mark) == today():
        print(f"The {job} was already sent today.")
        return 0
    private = core.load_private()
    core.wire(private)
    core.load_universe()
    watch = notify._watch()
    cfg = notify.settings()
    with core.client() as c:
        if job == "brief":
            if cfg.get("resday", True):
                try:
                    msg = resday_text(c, watch)
                    if msg:
                        notify.send(msg, html=True)
                except Exception as exc:
                    print(f"Results-day preview failed: {type(exc).__name__}: {str(exc)[:120]}")
            if cfg.get("brief", True):
                notify.send(brief_text(c, st, private, watch), html=True)
        elif job == "wrap":
            if cfg.get("wrap", True):
                notify.send(wrap_text(c, st, watch), html=True)
        elif job == "weekly":
            if cfg.get("weekly", True):
                notify.send(weekly_text(st, watch), html=True)
        n = len(core.OUTBOX)
        sent = core.flush(c)
    if sent or not n:
        st[mark] = today()
    core.save_state(st)
    print(f"{job}: sent {sent} of {n} message(s).")
    return 0 if sent == n else 1
