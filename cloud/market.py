"""Market alerts for the GitHub job, at the laptop's pace and in its words (backend/notify.py):

    price alerts       your open alerts (from cloud/private.enc), checked every run; a hit is marked so it fires once
    thesis breakers    "price" and "pe" lines checked every run (the result- and shareholding-based ones need the
                       laptop's database and are left alone here)
    unusual volume     your names trading at 3x their usual volume, once a day each (as volx.check)
    US FDA recalls     Indian drug makers on openFDA, every 6 hours (as usmkt.run_forever)
    SEBI offer docs    new DRHP every run, RHP and final documents hourly (as drhp.poll_forever)

Prices are Yahoo's (about 15 minutes late), as on the laptop. A first read of each feed only records."""
import html
import re
import time
from datetime import datetime

from core import now_ist, today

SEBI_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,*/*", "Accept-Language": "en-IN,en;q=0.9"}
VOL_X = 3.0                 # as volx.check
MIN_TURNOVER_CR = 2         # as volx.spikes
KEEP_IDS = 3000


def _due(st: dict, mark: str, seconds: float) -> bool:
    last = st.setdefault("marks", {}).get(mark, 0)
    if time.time() - last >= seconds:
        st["marks"][mark] = time.time()
        return True
    return False


def _remember(st: dict, key: str, ids) -> None:
    """Ids already seen, oldest dropped past KEEP_IDS (feeds return their newest items, so old ids never come back)."""
    d = st.setdefault(key, {})
    for i in ids:
        d.setdefault(i, time.time())
    if len(d) > KEEP_IDS:
        for k in sorted(d, key=d.get)[: len(d) - KEEP_IDS]:
            del d[k]


def _market_open_part() -> float:
    """How much of the trading day has gone (09:15 to 15:30 IST), so a half-day's volume is compared fairly."""
    now = now_ist()
    mins = now.hour * 60 + now.minute - (9 * 60 + 15)
    if now.weekday() >= 5 or mins >= 375 or mins <= 0:
        return 1.0
    return max(0.15, mins / 375)


# ---- prices ---------------------------------------------------------------------------------------------------------
def prices(symbols) -> dict:
    """symbol -> {last, chg, prev, date, vol, avg_vol} from a month of Yahoo daily bars."""
    import pandas as pd
    import yfinance as yf
    syms = sorted({s for s in symbols if s})
    if not syms:
        return {}
    df = yf.download([s + ".NS" for s in syms], period="1mo", interval="1d", auto_adjust=False, progress=False,
                     threads=True, group_by="ticker")
    multi = isinstance(df.columns, pd.MultiIndex)
    out = {}
    for s in syms:
        try:
            d = (df[s + ".NS"] if multi else df).dropna(subset=["Close"])
            if len(d) < 2:
                continue
            last, prev = float(d["Close"].iloc[-1]), float(d["Close"].iloc[-2])
            vols = [float(v) for v in d["Volume"].iloc[:-1].tail(20) if v == v]
            out[s] = {"last": last, "prev": prev, "chg": (last / prev - 1) * 100, "date": d.index[-1].strftime("%Y-%m-%d"),
                      "vol": float(d["Volume"].iloc[-1] or 0), "avg_vol": sum(vols) / len(vols) if vols else None}
        except Exception:
            continue
    return out


def price_alerts(private: dict, px: dict) -> bool:
    """Your open price alerts. Returns True when one fired, so the caller saves cloud/private.enc."""
    from backend import notify
    fired = False
    for a in private.get("alerts", []):
        q = px.get(a.get("symbol"))
        if a.get("hit_ts") or not q:
            continue
        hit = q["last"] >= a["level"] if a["op"] == ">" else q["last"] <= a["level"]
        if hit:
            notify.on_price_alert(a["symbol"], a["op"], a["level"], q["last"])
            a.update(hit_ts=time.time(), hit_px=q["last"])
            fired = True
    return fired


def breakers(private: dict, px: dict, st: dict) -> bool:
    """Thesis breakers on price and P/E. The state is kept in the breaker itself, as on the laptop."""
    from backend import breakers as br, notify
    changed = False
    for b in private.get("breakers", []):
        if b.get("metric") not in ("price", "pe"):
            continue
        q = px.get(b["symbol"])
        if not q:
            continue
        if b["metric"] == "price":
            v, asof = q["last"], q["date"]
        else:
            eps = _eps(b["symbol"], st)
            if not eps or eps <= 0:
                continue
            v, asof = round(q["last"] / eps, 1), q["date"]
        state = "BROKEN" if br._broken(b["op"], v, b["value"]) else "holding"
        before = b.get("state")
        b.update(last_value=v, last_asof=asof, checked=time.time())
        if state != before:
            b["state"] = state
            changed = True
            if before is not None:
                notify.on_breaker(b, before)
    return changed


def _eps(sym: str, st: dict):
    """Trailing EPS from Yahoo, re-read once a day."""
    memo = st.setdefault("eps", {})
    got = memo.get(sym)
    if got and got[1] == today():
        return got[0]
    try:
        import yfinance as yf
        eps = yf.Ticker(sym + ".NS").info.get("trailingEps")
    except Exception:
        eps = None
    memo[sym] = [eps, today()]
    return eps


def volume(watch: set, px: dict, st: dict) -> None:
    """Your names at 3x their usual volume, once a day each, with the latest filing as the likely reason."""
    from backend import notify
    now = now_ist()
    if now.weekday() >= 5 or not (9 * 60 + 30 <= now.hour * 60 + now.minute <= 16 * 60 + 30):
        return
    part = _market_open_part()
    sent = st.setdefault("volx", {})
    for sym in sorted(watch):
        q = px.get(sym)
        if not q or not q.get("avg_vol") or q["date"] != today():
            continue
        vx = q["vol"] / q["avg_vol"] / part
        turnover = q["vol"] * q["last"] / 1e7
        key = f"{today()}|{sym}"
        if vx < VOL_X or turnover < MIN_TURNOVER_CR or key in sent:
            continue
        sent[key] = time.time()
        last = (st.get("latest") or {}).get(sym)
        why = f"Latest filing: {last[1][:160]}" if last else "No filing on it in the last two days."
        notify.send(f"<b>VOLUME | {notify.h(sym)} trading {vx:.1f}x its usual volume</b>\n"
                    f"Rs {notify.inr(q['last'], 2)} ({q['chg']:+.1f}% today), Rs {notify.inr(turnover, 0)} cr traded\n{notify.h(why)}",
                    html=True)
    for k in [k for k in sent if not k.startswith(today())]:
        del sent[k]


# ---- US FDA recalls ---------------------------------------------------------------------------------------------------
def fda(c, st: dict) -> None:
    from backend import notify, usmkt
    if not _due(st, "fda", 6 * 3600 - 600):
        return
    r = c.get("https://api.fda.gov/drug/enforcement.json", params={"search": 'country:"India"', "sort": "report_date:desc", "limit": 100})
    r.raise_for_status()
    first = "fda" not in st
    seen = st.setdefault("fda", {})
    new, told = [], set()
    for x in r.json().get("results", []):
        rid = x.get("recall_number") or f"{x.get('recalling_firm')}|{x.get('report_date')}|{(x.get('product_description') or '')[:40]}"
        if rid in seen:
            continue
        new.append(rid)
        sym = usmkt._firm_symbol(x.get("recalling_firm"))
        same = (sym, (x.get("reason_for_recall") or "")[:80])        # one recall is often filed once per pack size
        if sym and not first and same not in told:
            told.add(same)
            rep = x.get("report_date") or ""
            notify.on_fda({"firm": x.get("recalling_firm"), "symbol": sym, "reported": f"{rep[:4]}-{rep[4:6]}-{rep[6:8]}",
                           "classification": x.get("classification"), "reason": x.get("reason_for_recall"),
                           "product": (x.get("product_description") or "")[:150]})
    _remember(st, "fda", new)
    print(f"FDA: {len(new)} new recall(s) from Indian firms" + (" (first read, recorded)" if first else ""))


# ---- SEBI offer documents -----------------------------------------------------------------------------------------------
def sebi(c, st: dict) -> None:
    from backend import drhp, notify
    kinds = ["DRHP"] + (["RHP", "FINAL"] if _due(st, "sebi_rhp", 3300) else [])
    seen = st.setdefault("sebi", {})
    for kind in kinds:
        r = c.get(drhp.LIST_URL.format(smid=drhp.LISTS[kind]), headers=SEBI_HEADERS)
        r.raise_for_status()
        rows = drhp.TITLE_RE.findall(r.text)
        hrefs = {h for _, h, _ in rows}
        rows += [x for x in drhp.ROW_RE.findall(r.text) if x[1] not in hrefs]
        first = f"_{kind}" not in seen
        new = []
        for date_s, href, raw in rows:
            m = re.search(r"_(\d+)\.html", href)
            title = html.unescape(re.sub(r"<.*", "", raw, flags=re.S)).strip()
            if not m or not title or m.group(1) in seen:
                continue
            new.append(m.group(1))
            try:
                recent = (now_ist().date() - datetime.strptime(date_s, "%b %d, %Y").date()).days <= 7
            except ValueError:
                recent = False
            if not first and recent:
                company, doc_type = drhp._split_title(title)
                notify.on_offer_doc(company, doc_type)
        _remember(st, "sebi", new + [f"_{kind}"])
        if new:
            print(f"SEBI {kind}: {len(new)} new" + (" (first read, recorded)" if first else ""))


# ---- the lot --------------------------------------------------------------------------------------------------------------
def run(c, st: dict, private: dict, watch: set) -> bool:
    """Every market check; one failing never stops the others. Returns True when cloud/private.enc changed."""
    changed = False
    old = time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 86400))
    st["latest"] = {k: v for k, v in (st.get("latest") or {}).items() if v[0][:10] >= old}
    syms = set(watch) | {a["symbol"] for a in private.get("alerts", []) if not a.get("hit_ts")}
    syms |= {b["symbol"] for b in private.get("breakers", []) if b.get("metric") in ("price", "pe")}
    try:
        px = prices(syms)
        print(f"Prices: {len(px)} of {len(syms)} names")
        changed |= price_alerts(private, px)
        changed |= breakers(private, px, st)
        volume(watch, px, st)
    except Exception as exc:
        print(f"Prices failed: {type(exc).__name__}: {str(exc)[:120]}")
    for name, fn in (("FDA", fda), ("SEBI", sebi)):
        try:
            fn(c, st)
        except Exception as exc:
            print(f"{name} failed: {type(exc).__name__}: {str(exc)[:120]}")
    return changed

