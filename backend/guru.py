"""Super-investors: where well-known individual investors hold 1% or more (from the shareholding filings), their bulk and
block deals, and takeover-code disclosures. A Telegram message when one of them buys, sells, or shows up as a new 1% holder.
The list lives in data/gurus.json, so names can be added or removed."""
import json
import re
import time
from pathlib import Path

from . import nse

FILE = Path(__file__).resolve().parent.parent / "data" / "gurus.json"
DEFAULT = {   # display name: words that must all appear in the holder or client name
    "Ashish Kacholia": ["ASHISH", "KACHOLIA"],
    "Vijay Kedia": ["VIJAY", "KEDIA"],
    "Kedia Securities (Vijay Kedia)": ["KEDIA", "SECURITIES"],
    "Mukul Agrawal": ["MUKUL", "AGRAWAL"],
    "Dolly Khanna": ["DOLLY", "KHANNA"],
    "Rajiv Khanna": ["RAJIV", "KHANNA"],
    "Sunil Singhania (Abakkus)": ["ABAKKUS"],
    "Ashish Dhawan": ["ASHISH", "DHAWAN"],
    "Porinju Veliyath": ["PORINJU"],
    "Radhakishan Damani": ["RADHAKISHAN", "DAMANI"],
    "Derive Trading (Damani)": ["DERIVE", "TRADING"],
    "Rekha Jhunjhunwala": ["REKHA", "JHUNJHUNWALA"],
    "Rare Enterprises": ["RARE", "ENTERPRISES"],
    "Madhuri Kela": ["MADHURI", "KELA"],
    "Anil Kumar Goel": ["ANIL", "KUMAR", "GOEL"],
    "Satpal Khattar": ["SATPAL", "KHATTAR"],
    "Nemish Shah": ["NEMISH", "SHAH"],
    "Vallabh Bhanshali": ["VALLABH", "BHANSHALI"],
    "Akash Bhanshali": ["AKASH", "BHANSHALI"],
    "Bengal Finance & Investment": ["BENGAL", "FINANCE", "INVESTMENT"],
    "Nalanda India": ["NALANDA"],
    "Malabar India": ["MALABAR", "INDIA", "FUND"],
    "Plutus Wealth": ["PLUTUS", "WEALTH"],
}
_memo = {"at": 0.0, "data": None}


_g = {"mt": None, "data": None}


def gurus() -> dict:
    """The list, re-read only when the file changes."""
    try:
        if not FILE.exists():
            FILE.write_text(json.dumps(DEFAULT, indent=1), encoding="utf-8")
        mt = FILE.stat().st_mtime
        if mt != _g["mt"]:
            _g.update(mt=mt, data=json.loads(FILE.read_text(encoding="utf-8")))
        return _g["data"]
    except Exception:
        return dict(DEFAULT)


def who(name: str) -> str | None:
    up = re.sub(r"[^A-Z ]", " ", (name or "").upper())
    words = set(up.split())
    for g, need in gurus().items():
        if all(w in words for w in need):
            return g
    return None


def holdings() -> dict:
    """{guru: [{symbol, qe, pct, prev_pct, change}]} from the latest two shareholding filings of every company."""
    if _memo["data"] is not None and time.time() - _memo["at"] < 1800:
        return _memo["data"]
    latest: dict = {}
    for sym, qe, holders in nse.db.execute("SELECT symbol, qe, holders FROM shp WHERE holders IS NOT NULL ORDER BY symbol, qe DESC").fetchall():
        lst = latest.setdefault(sym, [])
        if len(lst) < 2:
            lst.append((qe, holders))
    out: dict = {}
    for sym, rows in latest.items():
        cur = {}
        for qe, hj in rows[:1]:
            for h in json.loads(hj or "[]"):
                g = who(h.get("name"))
                if g:
                    cur[g] = cur.get(g, 0) + (h.get("pct") or 0)
        prev = {}
        for qe, hj in rows[1:2]:
            for h in json.loads(hj or "[]"):
                g = who(h.get("name"))
                if g:
                    prev[g] = prev.get(g, 0) + (h.get("pct") or 0)
        compared = len(rows) > 1 and rows[1][1] not in (None, "", "[]")      # the quarter before has holder names on file
        for g in set(cur) | set(prev):
            c, p = cur.get(g), prev.get(g)
            change = None
            if compared:
                change = "NEW" if c and not p else "EXIT" if p and not c else "UP" if c - p >= 0.05 else "DOWN" if p - c >= 0.05 else "SAME"
            out.setdefault(g, []).append({"symbol": sym, "qe": rows[0][0], "pct": round(c, 2) if c else None, "prev_pct": round(p, 2) if p else None,
                                          "change": change})
    for g in out:
        out[g].sort(key=lambda r: -(r["pct"] or 0))
    _memo.update(at=time.time(), data=out)
    return out


def deals(days: int = 90) -> list[dict]:
    keys = ("date", "kind", "symbol", "name", "client", "side", "qty", "price")
    out = []
    for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM deals WHERE date >= date('now', ?) ORDER BY date DESC", (f"-{int(days)} day",)).fetchall():
        d = dict(zip(keys, r))
        g = who(d["client"])
        if g:
            d["guru"] = g
            d["value_cr"] = round((d["qty"] or 0) * (d["price"] or 0) / 1e7, 2)
            out.append(d)
    return out


def summary() -> dict:
    from . import notify
    watch = notify._watch()
    h = holdings()
    dl = deals()
    board = []
    for g in gurus():
        rows = h.get(g, [])
        board.append({"guru": g, "companies": sum(1 for r in rows if r["pct"]), "new": [r["symbol"] for r in rows if r["change"] == "NEW"],
                      "up": [r["symbol"] for r in rows if r["change"] == "UP"], "down": [r["symbol"] for r in rows if r["change"] == "DOWN"],
                      "exit": [r["symbol"] for r in rows if r["change"] == "EXIT"], "deals": sum(1 for x in dl if x["guru"] == g)})
    board.sort(key=lambda b: -(len(b["new"]) + len(b["up"]) + b["deals"] * 2 + b["companies"] / 100))
    overlap = {}
    for g, rows in h.items():
        for r in rows:
            if r["pct"]:
                overlap.setdefault(r["symbol"], []).append(g)
    crowd = sorted(([s, gs] for s, gs in overlap.items() if len(gs) >= 2), key=lambda x: -len(x[1]))[:40]
    mine = [{"symbol": s, "gurus": gs} for s, gs in overlap.items() if s in watch]
    return {"board": board, "deals": dl[:150], "crowd": crowd, "mine": mine, "names": list(gurus())}


def of(guru: str) -> list[dict]:
    g = next((x for x in gurus() if x.lower().startswith(guru.lower()) or guru.lower() in x.lower()), None)
    return holdings().get(g, []) if g else []


def on_holding(kind: str, d: dict) -> None:
    """Telegram: a super-investor's bulk or block deal, or a new 1% holding in a shareholding filing."""
    from . import notify
    if notify.settings().get("gurus", True) is False:
        return
    if kind == "deal":
        g = who(d.get("client"))
        if not g:
            return
        val = (d.get("qty") or 0) * (d.get("price") or 0) / 1e7
        notify.send(f"<b>SUPER-INVESTOR | {notify.h(g)} {notify.h((d.get('side') or '').lower())}s {notify.h(d.get('symbol'))}</b>\n"
                    f"{notify.h(d.get('kind'))} deal: {notify.inr(d.get('qty'))} shares at Rs {notify.inr(d.get('price'), 2)} "
                    f"(Rs {notify.inr(val, 1)} cr), {notify.h(d.get('date'))}\n{notify.h(d.get('client'))}", html=True)
    elif kind == "shp":
        for x in d.get("new_holders") or []:
            g = who(x.get("name"))
            if g:
                notify.send(f"<b>SUPER-INVESTOR | {notify.h(g)} now holds {x.get('pct', 0):.2f}% of {notify.h(d.get('symbol'))}</b>\n"
                            f"New 1%+ holder in the shareholding for the quarter to {notify.h(d.get('qe'))}", html=True)
        _memo["at"] = 0.0
