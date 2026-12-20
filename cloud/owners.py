"""Ownership alerts for the GitHub job, using the terminal's own parsing and alert code:
insider trades (backend/insider.py rules), promoter pledges, bulk and block deals, shareholding changes in your names
(backend/holdings.py), and super-investor moves (backend/guru.py).

Called from cloud/alerts.py once per run. Each part keeps its own memory in cloud/state.json and its own pace, the same
as the laptop: your names' insider trades hourly, the Nifty 500 every ~6 hours in rotation, pledges every 3 hours,
deals every run in market hours, your names' shareholding every 6 hours."""
import time

import core
from core import now_ist

NSE = "https://www.nseindia.com"
PIT_ROTATION = 25           # Nifty 500 companies read per run for insider trades (500 / 25 runs ~ 6 hours)
SHP_GURU_MAX = 10           # new market-wide shareholding filings read per run for super-investor holdings


class Refused(Exception):
    pass


def _get(c, path: str, **params):
    r = c.get(NSE + path, params=params or None)
    if r.status_code in (401, 403, 429):
        raise Refused(f"NSE answered {r.status_code}")
    r.raise_for_status()
    return r.json()


def _due(st: dict, mark: str, seconds: float) -> bool:
    last = st.setdefault("marks", {}).get(mark, 0)
    if time.time() - last >= seconds:
        st["marks"][mark] = time.time()
        return True
    return False


# ---- insider trades -----------------------------------------------------------------------------------------------
def insider(c, st: dict, watch: set) -> None:
    from backend import insider as ins, notify, universe
    seen = st.setdefault("insider", {})
    read = set(st.setdefault("pit_read", []))
    syms = []
    if _due(st, "pit_watch", 3300):
        syms += sorted(watch)
    members = sorted(universe.members)
    if members:
        pos = st.get("pit_pos", 0) % len(members)
        syms += [s for s in members[pos:pos + PIT_ROTATION] if s not in syms]
        st["pit_pos"] = pos + PIT_ROTATION
    recent = time.strftime("%Y-%m-%d", time.localtime(time.time() - 5 * 86400))
    for sym in syms:
        d = _get(c, "/api/corporates-pit", index="equities", symbol=sym)
        first = sym not in read
        for x in (d.get("data", []) if isinstance(d, dict) else []):
            rid = f"{x.get('did')}|{x.get('pid')}|{x.get('acqName')}|{x.get('secAcq')}"
            if rid in seen:
                continue
            seen[rid] = time.time()
            ev = {"symbol": (x.get("symbol") or sym).strip(), "company": x.get("company"), "person": (x.get("acqName") or "").strip(),
                  "category": x.get("personCategory"), "side": (x.get("tdpTransactionType") or x.get("acqMode") or "").strip(),
                  "mode": x.get("acqMode"), "sec_type": x.get("secType"), "qty": ins._f(x.get("secAcq")), "value": ins._f(x.get("secVal")),
                  "before_pct": ins._f(x.get("befAcqSharesPer")), "after_pct": ins._f(x.get("afterAcqSharesPer")),
                  "traded_from": x.get("acqfromDt"), "traded_to": x.get("acqtoDt"), "disclosed": ins._iso(x.get("date"))}
            if first or (ev["disclosed"] or "") < recent:
                continue                                    # the first read of a company, or old: record only
            before = len(core.OUTBOX)
            notify.on_insider(ev)
            if len(core.OUTBOX) > before:
                core.note_today(st, "INSIDER", symbol=ev["symbol"], person=ev["person"], side=ev["side"],
                                value_cr=round((ev["value"] or 0) / 1e7, 2), mine=ev["symbol"] in watch)
        read.add(sym)
        time.sleep(1.5)
    st["pit_read"] = sorted(read)


# ---- pledges, deals, shareholding -----------------------------------------------------------------------------------
def pledges(c, st: dict) -> None:
    from backend import holdings, notify, universe
    if not _due(st, "pledge", 3 * 3600):
        return
    known = st.setdefault("pledge", {})
    first = not known
    d = _get(c, "/api/corporate-pledgedata", index="equities")
    for x in d.get("data", []) if isinstance(d, dict) else []:
        sym = (x.get("symbol") or "").strip() or universe.symbol_for_name(x.get("comName") or "") or ""
        asof = holdings._qe(x.get("shp") or "") or (x.get("shp") or "")
        try:
            pp = float(str(x.get("percPromoterShares") or "0").strip() or 0)
        except ValueError:
            continue
        if not sym or not asof:
            continue
        prev = known.get(sym)
        known[sym] = [pp, asof]
        if not first and prev and prev[1] != asof and pp - (prev[0] or 0) >= 1:
            notify.on_holding("pledge", {"symbol": sym, "company": x.get("comName"), "asof": asof, "now": pp,
                                         "before": prev[0], "before_asof": prev[1]})


def deals(c, st: dict) -> None:
    from backend import guru, holdings, notify
    now = now_ist()
    if now.weekday() >= 5 or not 9 <= now.hour <= 19:
        return
    seen = st.setdefault("deals", {})
    first = not seen
    d = _get(c, "/api/snapshot-capital-market-largedeal")
    for kind, key in (("BULK", "BULK_DEALS_DATA"), ("BLOCK", "BLOCK_DEALS_DATA")):
        for x in d.get(key) or []:
            sym = (x.get("symbol") or "").strip()
            did = f"{kind}|{x.get('date')}|{sym}|{x.get('clientName')}|{x.get('buySell')}|{x.get('qty')}|{x.get('watp')}"
            if did in seen:
                continue
            seen[did] = time.time()
            if first:
                continue
            try:
                qty, price = float(str(x.get("qty") or 0).replace(",", "")), float(str(x.get("watp") or 0).replace(",", ""))
            except ValueError:
                qty, price = None, None
            ev = {"kind": kind, "symbol": sym, "name": x.get("name"), "client": x.get("clientName"), "side": x.get("buySell"),
                  "qty": qty, "price": price, "date": holdings._qe(x.get("date") or "") or x.get("date")}
            notify.on_holding("deal", ev)
            guru.on_holding("deal", ev)


def _shp_change(c, sym: str, rows: list) -> dict | None:
    """Read the latest two quarters' XBRL into the run's scratch database and let holdings.change() compare them."""
    from backend import holdings
    for x in reversed(rows[:2]):
        qe = holdings._qe(x.get("date") or "")
        r = c.get(x["xbrl"], timeout=40)
        if r.status_code != 200 or "<xbrl" not in r.text[:3000].lower():
            return None
        holdings._store_xbrl(sym, qe, x.get("broadcastDate"), x["xbrl"], r.text)
        time.sleep(1)
    ch = holdings.change(sym)
    return ch if ch and ch.get("prev_qe") else None


def shareholding(c, st: dict, watch: set) -> None:
    from backend import guru, holdings, notify, universe
    last = st.setdefault("shp_qe", {})
    # your names: a new quarter's shareholding, against the one before
    if _due(st, "shp_watch", 6 * 3600):
        for sym in sorted(watch):
            data = _get(c, "/api/corporate-share-holdings-master", index="equities", symbol=sym)
            rows = [x for x in (data if isinstance(data, list) else []) if x.get("xbrl")]
            qe = holdings._qe(rows[0].get("date") or "") if rows else None
            if not qe:
                continue
            if last.get(sym) and last[sym] != qe and len(rows) >= 2:
                ch = _shp_change(c, sym, rows)
                if ch:
                    notify.on_holding("shp", ch)
                    guru.on_holding("shp", ch)
            last[sym] = qe
            time.sleep(1.5)
    # the market: new shareholding filings in the Nifty 500, read for super-investors coming in
    if not _due(st, "shp_index", 1800):
        return
    data = _get(c, "/api/corporate-share-holdings-master", index="equities")
    first = "shp_index_seen" not in st
    seen = st.setdefault("shp_index_seen", {})
    todo = []
    for x in data if isinstance(data, list) else []:
        sym, qe = (x.get("symbol") or "").strip(), holdings._qe(x.get("date") or "")
        if not sym or not qe or not x.get("xbrl"):
            continue
        k = f"{sym}|{qe}"
        if k in seen:
            continue
        seen[k] = time.time()
        if not first and sym in universe.members and sym not in watch:
            todo.append(sym)
    for sym in todo[:SHP_GURU_MAX]:
        hist = _get(c, "/api/corporate-share-holdings-master", index="equities", symbol=sym)
        rows = [x for x in (hist if isinstance(hist, list) else []) if x.get("xbrl")]
        if len(rows) >= 2:
            ch = _shp_change(c, sym, rows)
            if ch:
                guru.on_holding("shp", ch)
        time.sleep(1.5)


def run(c, st: dict, watch: set) -> None:
    """All ownership checks. NSE refusing stops this part for the run; the next run tries again."""
    for name, fn, args in (("insider trades", insider, (c, st, watch)), ("pledges", pledges, (c, st)), ("deals", deals, (c, st)),
                           ("shareholding", shareholding, (c, st, watch))):
        try:
            fn(*args)
        except Refused as exc:
            print(f"{name}: {exc}; stopping ownership checks for this run")
            return
        except Exception as exc:
            print(f"{name} failed: {type(exc).__name__}: {str(exc)[:120]}")
