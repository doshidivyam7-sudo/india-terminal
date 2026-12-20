"""Idea generator: every company scored on the signals the terminal collects, with the reasons shown.

Positive: promoter and director buying, large orders against revenue, results ahead of their own trend, promoters
or funds raising their stake, a credible guidance record, a P/E low in its own range, promoters taking warrants.
Negative: serious red flags, rising pledges, results below trend, a P/E high in its range, heavy dilution.
It is a starting list for research, not a recommendation."""
import json
import time

from . import nse

_memo = {"at": 0.0, "rows": []}


def _add(table: dict, sym: str, pts: int, why: str, kind: str) -> None:
    if not sym:
        return
    r = table.setdefault(sym, {"symbol": sym, "score": 0, "plus": [], "minus": [], "signals": set()})
    r["score"] += pts
    (r["plus"] if pts > 0 else r["minus"]).append(why)
    r["signals"].add(kind)


def compute(days: int = 90) -> list[dict]:
    from . import holdings, notify, universe, valuation
    t: dict[str, dict] = {}
    since = f"-{days} day"

    # insider buying and selling by promoters and directors
    for sym, buy, sell in nse.db.execute(
            "SELECT symbol, SUM(CASE WHEN lower(side) LIKE '%buy%' OR lower(side) LIKE '%purchase%' THEN value ELSE 0 END), "
            "SUM(CASE WHEN lower(side) LIKE '%sell%' OR lower(side) LIKE '%sale%' THEN value ELSE 0 END) FROM insider "
            "WHERE disclosed >= date('now', ?) AND (lower(category) LIKE '%promoter%' OR lower(category) LIKE '%director%') GROUP BY symbol",
            (since,)).fetchall():
        net = ((buy or 0) - (sell or 0)) / 1e7
        if net >= 1:
            _add(t, sym, 3 if net >= 10 else 2, f"promoters/directors bought a net Rs {net:,.1f} cr", "insider")
        elif net <= -5:
            _add(t, sym, -1, f"promoters/directors sold a net Rs {abs(net):,.1f} cr", "insider")

    # orders against annual revenue
    for sym, ratio, val in nse.db.execute(
            "SELECT symbol, SUM(ratio), SUM(value_cr) FROM (SELECT DISTINCT symbol, value_cr, ratio FROM orders WHERE filed >= date('now', '-60 day') "
            "AND ratio IS NOT NULL AND COALESCE(kind, 'ORDER') = 'ORDER') GROUP BY symbol").fetchall():
        if ratio and ratio >= 10:
            _add(t, sym, 3 if ratio >= 25 else 2, f"orders worth {ratio:.0f}% of annual revenue in 60 days (Rs {val:,.0f} cr)", "orders")

    # results verdicts (latest per company)
    seen = set()
    for sym, data in nse.db.execute(
            "SELECT f.symbol, s.data FROM results_filed f JOIN result_summary s ON s.key = f.key WHERE f.symbol IS NOT NULL "
            "AND s.data IS NOT NULL AND f.published >= date('now', ?) ORDER BY f.published DESC", (since,)).fetchall():
        if sym in seen:
            continue
        seen.add(sym)
        v = (json.loads(data) or {}).get("verdict") or {}
        lab = v.get("label")
        pts = {"STRONG": 2, "ABOVE TREND": 1, "BELOW TREND": -1, "WEAK": -2}.get(lab)
        if pts:
            _add(t, sym, pts, f"latest results {lab.lower()}" + (f" ({'; '.join(v.get('why', [])[:2])})" if v.get("why") else ""), "results")

    # ownership changes
    for sym in [r[0] for r in nse.db.execute("SELECT symbol FROM shp WHERE promoter IS NOT NULL GROUP BY symbol HAVING COUNT(*) >= 2").fetchall()]:
        ch = holdings.change(sym) or {}
        if (ch.get("promoter_chg") or 0) >= 0.5:
            _add(t, sym, 1, f"promoter stake up {ch['promoter_chg']:.2f}pp", "ownership")
        if (ch.get("promoter_chg") or 0) <= -2:
            _add(t, sym, -1, f"promoter stake down {abs(ch['promoter_chg']):.2f}pp", "ownership")
        inst = (ch.get("fpi_chg") or 0) + (ch.get("mf_chg") or 0)
        if inst >= 1:
            _add(t, sym, 1, f"FPIs and mutual funds added {inst:.2f}pp", "ownership")

    # pledges
    for sym, now, asof in nse.db.execute(
            "SELECT symbol, pledged_pct_of_promoter, asof FROM pledge p WHERE asof = (SELECT MAX(asof) FROM pledge q WHERE q.symbol = p.symbol)").fetchall():
        prev = nse.db.execute("SELECT pledged_pct_of_promoter FROM pledge WHERE symbol = ? AND asof < ? ORDER BY asof DESC LIMIT 1", (sym, asof)).fetchone()
        if prev and now is not None and prev[0] is not None and now - prev[0] >= 2:
            _add(t, sym, -2, f"promoter pledge rose to {now:.1f}%", "pledge")
        elif now and now >= 50:
            _add(t, sym, -1, f"{now:.0f}% of promoter shares pledged", "pledge")

    # serious red flags
    for sym, labels in nse.db.execute(
            "SELECT symbol, group_concat(label, '; ') FROM redflags WHERE severity = 'HIGH' AND published >= date('now', ?) AND symbol IS NOT NULL "
            "GROUP BY symbol", (since,)).fetchall():
        _add(t, sym, -3, f"red flag: {labels[:120]}", "flags")

    # fund raising
    for sym, kind, dil, promoter in nse.db.execute(
            "SELECT symbol, kind, dilution_pct, promoter FROM funding WHERE kind IS NOT NULL AND filed >= date('now', ?) AND symbol IS NOT NULL",
            (since,)).fetchall():
        if kind in ("WARRANTS", "PREFERENTIAL") and promoter:
            _add(t, sym, 1, f"promoters subscribing to {kind.lower()}", "funding")
        elif dil and dil >= 10:
            _add(t, sym, -1, f"{kind.lower()} diluting {dil:.0f}%", "funding")

    # guidance credibility and valuation, for companies already on the list
    try:
        from . import guidance
        for row in guidance.overview():
            if row.get("credibility") is not None and row.get("scored", 0) >= 2:
                if row["credibility"] >= 70:
                    _add(t, row["symbol"], 1, f"management guidance credibility {row['credibility']}%", "guidance")
                elif row["credibility"] <= 35:
                    _add(t, row["symbol"], -1, f"management guidance credibility {row['credibility']}%", "guidance")
    except Exception:
        pass
    for sym, (_at, b) in list(valuation._memo.items()):
        if b.get("ok") and sym in t:
            if b["percentile"] <= 25:
                _add(t, sym, 1, f"P/E {b['pe']}x, {b['percentile']}th percentile of its own range", "valuation")
            elif b["percentile"] >= 85:
                _add(t, sym, -1, f"P/E {b['pe']}x, {b['percentile']}th percentile of its own range", "valuation")

    watch = notify._watch()
    px = {r["symbol"]: r for r in universe.rows()}
    names = dict(universe.master)
    out = []
    for sym, r in t.items():
        p = px.get(sym) or {}
        out.append({"symbol": sym, "name": names.get(sym) or (universe.members.get(sym) or {}).get("name", ""), "score": r["score"],
                    "plus": r["plus"], "minus": r["minus"], "signals": sorted(r["signals"]), "n_signals": len(r["signals"]),
                    "mine": sym in watch, "last": p.get("last"), "chg": p.get("chg"), "r1m": p.get("r1m"),
                    "industry": (universe.members.get(sym) or {}).get("industry", "")})
    out.sort(key=lambda r: (-r["score"], -r["n_signals"]))
    return out


def ranked(force: bool = False) -> dict:
    if force or time.time() - _memo["at"] > 600 or not _memo["rows"]:
        _memo.update(rows=compute(), at=time.time())
    rows = _memo["rows"]
    return {"top": [r for r in rows if r["score"] > 0][:80], "avoid": sorted([r for r in rows if r["score"] < 0], key=lambda r: r["score"])[:60],
            "mine": [r for r in rows if r["mine"]], "computed": _memo["at"], "companies": len(rows)}
