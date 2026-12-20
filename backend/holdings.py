"""Who owns what, and what changed: quarterly shareholding (promoters, foreign and domestic institutions, mutual
funds, insurers, retail, every named holder above 1%), promoter pledges, bulk and block deals, and SAST disclosures.

Sources are NSE's own lists. The quarterly detail comes from each shareholding filing's XBRL. Your names are read
first, then the Nifty 500, then everyone else, at a polite pace (one file every two seconds)."""
import asyncio
import json
import re
import time
from datetime import datetime

import httpx

from . import nse

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS shp (
        symbol TEXT, qe TEXT, broadcast TEXT, promoter REAL, public REAL, fpi REAL, dii REAL, mf REAL, insurance REAL,
        retail REAL, hni REAL, holders TEXT, xbrl TEXT, PRIMARY KEY (symbol, qe));
    CREATE TABLE IF NOT EXISTS shp_index (symbol TEXT, qe TEXT, broadcast TEXT, xbrl TEXT, name TEXT, PRIMARY KEY (symbol, qe));
    CREATE TABLE IF NOT EXISTS pledge (
        symbol TEXT, asof TEXT, promoter_pct REAL, pledged_pct_of_promoter REAL, pledged_pct_of_total REAL, broadcast TEXT,
        PRIMARY KEY (symbol, asof));
    CREATE TABLE IF NOT EXISTS deals (
        id TEXT PRIMARY KEY, date TEXT, kind TEXT, symbol TEXT, name TEXT, client TEXT, side TEXT, qty REAL, price REAL, seen REAL);
    CREATE INDEX IF NOT EXISTS deals_date ON deals (date);
    CREATE TABLE IF NOT EXISTS sast (
        id TEXT PRIMARY KEY, symbol TEXT, company TEXT, acquirer TEXT, kind TEXT, mode TEXT, shares REAL, after_shares REAL,
        promoter TEXT, period TEXT, stamp TEXT, link TEXT);
    """
)
nse.db.commit()

BASE = "https://www.nseindia.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
           "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
           "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-shareholding-pattern"}
status = {"last": None, "error": None, "xbrl_read": 0, "queue": 0, "deals": 0}
listeners = []          # callables(kind, payload) for alerts: ("pledge", {...}), ("deal", {...}), ("shp", {...})

CATS = {
    "promoter": "ShareholdingOfPromoterAndPromoterGroup", "public": "PublicShareholding", "fpi": "InstitutionsForeign",
    "dii": "InstitutionsDomestic", "mf": "MutualFundsOrUTI", "insurance": "InsuranceCompanies",
    "retail": "ResidentIndividualShareholdersHoldingNominalShareCapitalUpToRsTwoLakh",
    "hni": "ResidentIndividualShareholdersHoldingNominalShareCapitalInExcessOfRsTwoLakh",
}
# the sections of the shareholding table that belong to the promoter group (everything else is public)
PROMOTER_STEMS = {"IndividualsOrHUF", "OthersIndianShareholders", "CentralGovernmentOrStateGovernments", "FinancialInstitutionsOrBanks",
                  "IndividualsNonResidentIndividualsOrForeignIndividuals", "OthersForeignShareholders", "Government", "Institutions",
                  "ForeignPortfolioInvestorPromoter", "BodiesCorporatePromoter"}
FACT = re.compile(r'<in-bse-shp:(\w+)\s+[^>]*?contextRef="([^"]+)"[^>]*>([^<]*)<', re.S)


def _qe(text: str) -> str | None:
    for fmt in ("%d-%b-%Y", "%d-%B-%Y"):
        try:
            return datetime.strptime(text.strip().title(), fmt).strftime("%Y-%m-%d")
        except (ValueError, AttributeError):
            continue
    return None


def parse_xbrl(xml: str) -> dict:
    """Category percentages and named holders from one shareholding XBRL file."""
    pct, names = {}, {}
    for tag, ctx, val in FACT.findall(xml):
        if tag == "ShareholdingAsAPercentageOfTotalNumberOfShares":
            try:
                pct[ctx] = float(val) * 100
            except ValueError:
                pass
        elif tag == "NameOfTheShareholder" and val.strip():
            names[ctx] = val.strip()
    out = {}
    for key, stem in CATS.items():
        v = pct.get(f"{stem}_ContextI")
        out[key] = round(v, 2) if v is not None else None
    holders = {}
    for ctx, name in names.items():
        v = pct.get(ctx)
        if v is None and ctx.startswith("D_"):          # the name sits on "D_<x>", the percentage on "<x>"
            v = pct.get(ctx[2:])
            ctx = ctx[2:]
        if v is None or v < 1 or len(name) < 3 or re.fullmatch(r"[\d\W]+|nil|na|n\.a\.?", name, re.I):
            continue
        stem = re.sub(r"_Context\w*$", "", ctx)
        group = "promoter" if stem in PROMOTER_STEMS else "public"
        holders[name] = max(holders.get(name, (0, ""))[0], round(v, 2)), group
    out["holders"] = [{"name": n, "pct": p, "group": g} for n, (p, g) in sorted(holders.items(), key=lambda kv: -kv[1][0])]
    return out


def _store_xbrl(sym, qe, broadcast, url, xml) -> dict | None:
    d = parse_xbrl(xml)
    nse.db.execute("INSERT OR REPLACE INTO shp VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (sym, qe, broadcast, d["promoter"], d["public"], d["fpi"], d["dii"], d["mf"], d["insurance"], d["retail"], d["hni"],
                    json.dumps(d["holders"]), url))
    nse.db.commit()
    return change(sym)


def _watch() -> set:
    from . import notify
    return notify._watch()


def _tier(sym: str) -> int:
    from . import universe
    if sym in _watch():
        return 0
    return 1 if sym in universe.members else 2


async def _get(c: httpx.AsyncClient, url: str, **params):
    r = await c.get(url, params=params or None)
    if r.status_code in (401, 403, 429):
        raise PermissionError(f"NSE answered {r.status_code}")
    r.raise_for_status()
    return r


async def _index_latest(c) -> int:
    """NSE's list of every company's latest shareholding filing."""
    data = (await _get(c, f"{BASE}/api/corporate-share-holdings-master", index="equities")).json()
    return await asyncio.to_thread(_store_index, data)


def _store_index(data) -> int:
    n = 0
    for x in data if isinstance(data, list) else []:
        qe, sym = _qe(x.get("date") or ""), (x.get("symbol") or "").strip()
        if qe and sym and x.get("xbrl"):
            n += nse.db.execute("INSERT OR IGNORE INTO shp_index VALUES (?, ?, ?, ?, ?)", (sym, qe, x.get("broadcastDate"), x["xbrl"], x.get("name"))).rowcount
    nse.db.commit()
    return n


async def _index_history(c, sym: str) -> None:
    """Earlier quarters for one company (for quarter-on-quarter changes)."""
    data = (await _get(c, f"{BASE}/api/corporate-share-holdings-master", index="equities", symbol=sym)).json()
    await asyncio.to_thread(_store_history, sym, data)


def _store_history(sym, data) -> None:
    for x in (data if isinstance(data, list) else [])[:6]:
        qe = _qe(x.get("date") or "")
        if qe and x.get("xbrl"):
            nse.db.execute("INSERT OR IGNORE INTO shp_index VALUES (?, ?, ?, ?, ?)", (sym, qe, x.get("broadcastDate"), x["xbrl"], x.get("name")))
    nse.db.commit()
    nse.cache_put("shp:hist:" + sym, 1)
    return None


def _todo(limit: int = 40) -> list[tuple]:
    rows = nse.db.execute("SELECT i.symbol, i.qe, i.broadcast, i.xbrl FROM shp_index i LEFT JOIN shp s ON s.symbol = i.symbol AND s.qe = i.qe "
                          "WHERE s.symbol IS NULL").fetchall()
    rows.sort(key=lambda r: (_tier(r[0]), r[1] < "2026-01-01", r[0]))
    status["queue"] = len(rows)
    return rows[:limit]


async def _read_xbrl(c, sym, qe, broadcast, url) -> None:
    r = await c.get(url)
    if r.status_code != 200 or "<xbrl" not in r.text[:3000].lower():
        await asyncio.to_thread(nse.db.execute, "INSERT OR REPLACE INTO shp VALUES (?, ?, ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, '[]', ?)",
                                (sym, qe, broadcast, url))
        return
    ch = await asyncio.to_thread(_store_xbrl, sym, qe, broadcast, url, r.text)
    status["xbrl_read"] += 1
    if ch and ch.get("qe") == qe and ch.get("prev_qe"):
        for fn in listeners:
            try:
                fn("shp", ch)
            except Exception:
                pass


async def _pledges(c) -> None:
    d = (await _get(c, f"{BASE}/api/corporate-pledgedata", index="equities")).json()
    for ev in await asyncio.to_thread(_store_pledges, d):
        _fire("pledge", ev)


def _fire(kind, payload) -> None:
    for fn in listeners:
        try:
            fn(kind, payload)
        except Exception:
            pass


def _store_pledges(d) -> list[dict]:
    events = []
    from . import universe
    for x in d.get("data", []) if isinstance(d, dict) else []:
        sym = (x.get("symbol") or "").strip() or universe.symbol_for_name(x.get("comName") or "") or ""
        asof = _qe(x.get("shp") or "") or (x.get("shp") or "")
        if not sym or not asof:
            continue
        try:
            pp = float(str(x.get("percPromoterShares") or "0").strip() or 0)
            pt = float(str(x.get("percTotShares") or "0").strip() or 0)
            ph = float(str(x.get("percPromoterHolding") or "0").strip() or 0)
        except ValueError:
            continue
        prev = nse.db.execute("SELECT pledged_pct_of_promoter, asof FROM pledge WHERE symbol = ? ORDER BY asof DESC LIMIT 1", (sym,)).fetchone()
        cur = nse.db.execute("INSERT OR REPLACE INTO pledge VALUES (?, ?, ?, ?, ?, ?)", (sym, asof, ph, pp, pt, x.get("broadcastDt")))
        if prev is not None and prev[1] != asof and pp - (prev[0] or 0) >= 1:
            events.append({"symbol": sym, "company": x.get("comName"), "asof": asof, "now": pp, "before": prev[0], "before_asof": prev[1]})
    nse.db.commit()
    return events


async def _deals(c) -> None:
    d = (await _get(c, f"{BASE}/api/snapshot-capital-market-largedeal")).json()
    for ev in await asyncio.to_thread(_store_deals, d):
        _fire("deal", ev)


def _store_deals(d) -> list[dict]:
    events = []
    for kind, key in (("BULK", "BULK_DEALS_DATA"), ("BLOCK", "BLOCK_DEALS_DATA")):
        for x in d.get(key) or []:
            sym = (x.get("symbol") or "").strip()
            did = f"{kind}|{x.get('date')}|{sym}|{x.get('clientName')}|{x.get('buySell')}|{x.get('qty')}|{x.get('watp')}"
            try:
                qty, price = float(str(x.get("qty") or 0).replace(",", "")), float(str(x.get("watp") or 0).replace(",", ""))
            except ValueError:
                qty, price = None, None
            day = _qe(x.get("date") or "") or x.get("date")
            cur = nse.db.execute("INSERT OR IGNORE INTO deals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                 (did, day, kind, sym, x.get("name"), (x.get("clientName") or "").strip(), x.get("buySell"), qty, price, time.time()))
            if cur.rowcount:
                status["deals"] += 1
                events.append({"kind": kind, "symbol": sym, "name": x.get("name"), "client": x.get("clientName"), "side": x.get("buySell"),
                               "qty": qty, "price": price, "date": day})
    nse.db.commit()
    return events


async def _sast(c) -> None:
    d = (await _get(c, f"{BASE}/api/corporate-sast-reg29", index="equities")).json()
    await asyncio.to_thread(_store_sast, d)


def _store_sast(d) -> None:
    for x in d.get("data", []) if isinstance(d, dict) else []:
        def num(v):
            try:
                return float(str(v).replace(",", ""))
            except (TypeError, ValueError):
                return None
        sid = str(x.get("application_no") or f"{x.get('symbol')}|{x.get('acquirerName')}|{x.get('timestamp')}")
        nse.db.execute("INSERT OR IGNORE INTO sast VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (sid, x.get("symbol"), x.get("company"), (x.get("acquirerName") or "").strip(), x.get("acqSaleType"), x.get("acquisitionMode"),
                        num(x.get("noOfShareAcq")) or num(x.get("noOfShareSale")), num(x.get("noOfShareAft")), x.get("promoterType"),
                        x.get("acquirerDate"), x.get("timestamp"), x.get("attachement")))
    nse.db.commit()


async def run_forever() -> None:
    from . import yahoo
    await asyncio.sleep(50)
    last = {"index": 0.0, "pledge": 0.0, "deals": 0.0, "sast": 0.0}
    async with httpx.AsyncClient(headers=HEADERS, timeout=40, follow_redirects=True) as c:
        while True:
            try:
                if time.time() - last["index"] > 1800:
                    await c.get(f"{BASE}/companies-listing/corporate-filings-shareholding-pattern")
                    await _index_latest(c)
                    last["index"] = time.time()
                if time.time() - last["pledge"] > 3 * 3600:
                    await _pledges(c)
                    last["pledge"] = time.time()
                if time.time() - last["sast"] > 1800:
                    await _sast(c)
                    last["sast"] = time.time()
                now = datetime.now()
                if now.weekday() < 5 and 9 <= now.hour <= 19 and time.time() - last["deals"] > 900:
                    await _deals(c)
                    last["deals"] = time.time()
                # history for your names and the Nifty 500, a few each round
                from . import universe
                want = sorted(_watch() | set(universe.members), key=_tier)
                need = await asyncio.to_thread(lambda: [s for s in want if nse.cache_get("shp:hist:" + s, 60 * 86400) is None][:4])
                for s in need:
                    await _index_history(c, s)
                    await asyncio.sleep(2)
                for sym, qe, broadcast, url in await asyncio.to_thread(_todo, 8):
                    await _read_xbrl(c, sym, qe, broadcast, url)
                    await asyncio.sleep(2)
                status.update(last=time.time(), error=None)
            except PermissionError as exc:
                status["error"] = str(exc) + "; pausing 15 minutes"
                await asyncio.sleep(900)
            except Exception as exc:
                status["error"] = type(exc).__name__
                await asyncio.sleep(30)
            await asyncio.sleep(3 if status["queue"] else 120)


# ---------------------------------------------------------------- reading it back
KEYS = ("symbol", "qe", "broadcast", "promoter", "public", "fpi", "dii", "mf", "insurance", "retail", "hni", "holders")


def history(sym: str, n: int = 6) -> list[dict]:
    rows = [dict(zip(KEYS, r)) for r in nse.db.execute(
        f"SELECT {', '.join(KEYS)} FROM shp WHERE symbol = ? AND promoter IS NOT NULL ORDER BY qe DESC LIMIT ?", (sym.upper(), n)).fetchall()]
    for r in rows:
        r["holders"] = json.loads(r["holders"] or "[]")
    return rows


def change(sym: str) -> dict | None:
    """Latest quarter against the one before: stake changes in percentage points, and holders who came or went."""
    h = history(sym, 2)
    if not h:
        return None
    cur = h[0]
    out = {"symbol": sym.upper(), "qe": cur["qe"], "broadcast": cur["broadcast"], **{k: cur[k] for k in CATS}}
    if len(h) < 2:
        return out
    prev = h[1]
    out["prev_qe"] = prev["qe"]
    for k in CATS:
        out[k + "_chg"] = round(cur[k] - prev[k], 2) if cur[k] is not None and prev[k] is not None else None
    before = {x["name"].upper(): x["pct"] for x in prev["holders"]}
    now = {x["name"].upper(): x["pct"] for x in cur["holders"]}
    out["new_holders"] = [x for x in cur["holders"] if x["name"].upper() not in before]
    out["exited"] = [{"name": n, "pct": p} for n, p in before.items() if n not in now]
    out["moved"] = sorted([{"name": x["name"], "pct": x["pct"], "chg": round(x["pct"] - before[x["name"].upper()], 2)}
                           for x in cur["holders"] if x["name"].upper() in before and abs(x["pct"] - before[x["name"].upper()]) >= 0.25],
                          key=lambda x: -abs(x["chg"]))
    return out


_movers = {"at": 0.0, "rows": []}


def movers(limit: int = 150) -> list[dict]:
    if time.time() - _movers["at"] < 600 and _movers["rows"]:
        return _movers["rows"][:limit]
    _movers.update(rows=_movers_calc(400), at=time.time())
    return _movers["rows"][:limit]


def _movers_calc(limit: int = 150) -> list[dict]:
    """Every company with two quarters on file, biggest moves first, your names on top."""
    syms = [r[0] for r in nse.db.execute("SELECT symbol FROM shp WHERE promoter IS NOT NULL GROUP BY symbol HAVING COUNT(*) >= 2").fetchall()]
    watch = _watch()
    out = []
    for s in syms:
        ch = change(s)
        if not ch or not ch.get("prev_qe"):
            continue
        ch["mine"] = s in watch
        ch["score"] = max(abs(ch.get(k + "_chg") or 0) for k in ("promoter", "fpi", "dii", "mf")) + 0.5 * len(ch.get("new_holders") or [])
        out.append(ch)
    out.sort(key=lambda x: (not x["mine"], -x["score"]))
    return out[:limit]


def pledges(symbol: str | None = None, limit: int = 200) -> list[dict]:
    keys = ("symbol", "asof", "promoter_pct", "pledged_pct_of_promoter", "pledged_pct_of_total", "broadcast")
    if symbol:
        return [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM pledge WHERE symbol = ? ORDER BY asof DESC LIMIT 12", (symbol.upper(),)).fetchall()]
    return [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM pledge p WHERE asof = (SELECT MAX(asof) FROM pledge q WHERE q.symbol = p.symbol) AND pledged_pct_of_promoter > 0 "
        "ORDER BY pledged_pct_of_promoter DESC LIMIT ?", (limit,)).fetchall()]


def deals(symbol: str | None = None, days: int = 30, limit: int = 400) -> list[dict]:
    keys = ("date", "kind", "symbol", "name", "client", "side", "qty", "price")
    where, args = ["date >= date('now', ?)"], [f"-{int(days)} day"]
    if symbol:
        where, args = ["symbol = ?"], [symbol.upper()]
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM deals WHERE {' AND '.join(where)} ORDER BY date DESC, qty * price DESC LIMIT ?", (*args, limit)).fetchall()]
    for r in rows:
        r["value_cr"] = round(r["qty"] * r["price"] / 1e7, 2) if r["qty"] and r["price"] else None
    return rows


def sast_list(symbol: str | None = None, limit: int = 200) -> list[dict]:
    keys = ("symbol", "company", "acquirer", "kind", "mode", "shares", "after_shares", "promoter", "period", "stamp", "link")
    where, args = ("WHERE symbol = ?", (symbol.upper(),)) if symbol else ("", ())
    return [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM sast {where} ORDER BY stamp DESC LIMIT ?", (*args, limit)).fetchall()]
