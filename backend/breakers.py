"""Thesis breakers: for each name you follow, the few things that would break your thesis ("EBITDA margin below 18",
"promoter pledge above 10", "PAT growth below 0"). Checked against every new result, shareholding and price, and
you are told the moment one breaks (and when it recovers)."""
import asyncio
import json
import time

from . import nse, results

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS breakers (
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, metric TEXT, op TEXT, value REAL, note TEXT, created REAL,
        state TEXT, last_value REAL, last_asof TEXT, checked REAL);
    """
)
nse.db.commit()

listeners = []      # callables(breaker dict, previous state)

# metric -> (label, unit, how to read it)
METRICS = {
    "revenue_yoy": ("Revenue growth YoY", "%"), "pat_yoy": ("Profit growth YoY", "%"), "ebitda_m": ("EBITDA margin", "%"),
    "pat_m": ("Net margin", "%"), "revenue_qoq": ("Revenue growth QoQ", "%"), "eps_yoy": ("EPS growth YoY", "%"),
    "nii_yoy": ("NII growth YoY (banks)", "%"), "provisions_yoy": ("Provisions growth YoY (banks)", "%"),
    "promoter": ("Promoter holding", "%"), "promoter_chg": ("Promoter holding change QoQ", "pp"), "pledge": ("Promoter shares pledged", "%"),
    "fpi_chg": ("FPI holding change QoQ", "pp"), "price": ("Share price", "Rs"), "pe": ("P/E (trailing)", "x"),
    "pe_percentile": ("P/E percentile vs own history", "%"),
}
ALIASES = {"margin": "ebitda_m", "ebitda margin": "ebitda_m", "revenue growth": "revenue_yoy", "sales growth": "revenue_yoy",
           "profit growth": "pat_yoy", "pat growth": "pat_yoy", "net margin": "pat_m", "pledge": "pledge", "promoter": "promoter",
           "price": "price", "pe": "pe", "p/e": "pe", "eps growth": "eps_yoy", "nii growth": "nii_yoy"}


def value_of(sym: str, metric: str) -> tuple[float | None, str | None]:
    """The current reading of a metric and what it is as of."""
    if metric in ("revenue_yoy", "pat_yoy", "ebitda_m", "pat_m", "revenue_qoq", "eps_yoy", "nii_yoy", "provisions_yoy"):
        _b, rows = results._rows(sym, None)
        if not rows:
            return None, None
        return rows[-1].get(metric), f"quarter to {rows[-1]['qe']}"
    if metric in ("promoter", "promoter_chg", "fpi_chg"):
        from . import holdings
        ch = holdings.change(sym) or {}
        return ch.get(metric), (f"shareholding {ch.get('qe')}" if ch else None)
    if metric == "pledge":
        from . import holdings
        p = holdings.pledges(sym)
        return (p[0]["pledged_pct_of_promoter"], f"pledge data {p[0]['asof']}") if p else (0.0, "no pledge on file")
    if metric == "price":
        from . import react
        q = react.quote(sym) or {}
        return q.get("last"), "now" if q.get("last") is not None else None
    if metric in ("pe", "pe_percentile"):
        from . import valuation
        b = valuation._memo.get(sym, (0, {}))[1]
        return (b.get("pe") if metric == "pe" else b.get("percentile")), (b.get("to") if b.get("ok") else None)
    return None, None


def _broken(op: str, v: float, limit: float) -> bool:
    return v < limit if op == "<" else v > limit if op == ">" else v <= limit if op == "<=" else v >= limit


def check(sym: str | None = None) -> list[dict]:
    """Re-read every breaker (or one company's) and report the ones whose state changed."""
    keys = ("id", "symbol", "metric", "op", "value", "note", "created", "state", "last_value", "last_asof", "checked")
    where, args = ("WHERE symbol = ?", (sym.upper(),)) if sym else ("", ())
    changed = []
    for row in nse.db.execute(f"SELECT {', '.join(keys)} FROM breakers {where}", args).fetchall():
        b = dict(zip(keys, row))
        v, asof = value_of(b["symbol"], b["metric"])
        state = "no data" if v is None else ("BROKEN" if _broken(b["op"], v, b["value"]) else "holding")
        nse.db.execute("UPDATE breakers SET state = ?, last_value = ?, last_asof = ?, checked = ? WHERE id = ?",
                       (state, v, asof, time.time(), b["id"]))
        if state != b["state"] and b["state"] is not None and state != "no data":
            nb = {**b, "state": state, "last_value": v, "last_asof": asof}
            changed.append(nb)
            for fn in listeners:
                try:
                    fn(nb, b["state"])
                except Exception:
                    pass
    nse.db.commit()
    return changed


def add(symbol: str, metric: str, op: str, value: float, note: str = "") -> dict:
    metric = ALIASES.get(metric.lower(), metric.lower())
    if metric not in METRICS:
        raise ValueError(f"Unknown measure. Use one of: {', '.join(METRICS)}")
    if op not in ("<", ">", "<=", ">="):
        raise ValueError("Use < or > (or <=, >=)")
    nse.db.execute("INSERT INTO breakers (symbol, metric, op, value, note, created) VALUES (?, ?, ?, ?, ?, ?)",
                   (symbol.upper(), metric, op, float(value), note[:200], time.time()))
    nse.db.commit()
    check(symbol)
    return listing(symbol)


def remove(bid: int) -> None:
    nse.db.execute("DELETE FROM breakers WHERE id = ?", (bid,))
    nse.db.commit()


def listing(symbol: str | None = None) -> dict:
    keys = ("id", "symbol", "metric", "op", "value", "note", "created", "state", "last_value", "last_asof", "checked")
    where, args = ("WHERE symbol = ?", (symbol.upper(),)) if symbol else ("", ())
    rows = [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM breakers {where} ORDER BY state = 'BROKEN' DESC, symbol", args).fetchall()]
    for r in rows:
        r["label"], r["unit"] = METRICS.get(r["metric"], (r["metric"], ""))
    return {"items": rows, "metrics": {k: v[0] for k, v in METRICS.items()}}


async def run_forever() -> None:
    await asyncio.sleep(200)
    while True:
        try:
            await asyncio.to_thread(check)
        except Exception:
            pass
        await asyncio.sleep(900)
