"""The weekly digest: one Telegram message on Saturday morning (10:00) with how your names did over the week, what they
filed that mattered, and the week's biggest order wins, capex, acquisitions, insider buys and the top idea scores."""
import asyncio
import json
from datetime import datetime

from . import nse, notify


def text() -> str:
    h, inr, pct = notify.h, notify.inr, notify.pct
    watch = sorted(notify._watch())
    out = [f"<b>WEEKLY DIGEST | week to {datetime.now().strftime('%d %b %Y')}</b>"]
    try:
        from . import react, universe
        px = {r["symbol"]: r for r in universe.rows()}
        rows = []
        for s in watch:
            r = px.get(s) or {}
            last = (react.quote(s) or {}).get("last") or r.get("last")
            if last is not None:
                rows.append((r.get("r1w"), f"{s:12}{inr(last, 2):>11}{pct(r.get('r1w')):>9}{pct(r.get('r1m')):>9}"))
        rows.sort(key=lambda x: -(x[0] if x[0] is not None else -999))
        if rows:
            out.append("<b>Your names</b> (week, month)\n<pre>" + h("\n".join(x[1] for x in rows)) + "</pre>")
    except Exception:
        pass

    def section(title, rows, fmt):
        if rows:
            out.append(f"<b>{title}</b>\n" + "\n".join(fmt(r) for r in rows))

    mine = ",".join("?" * len(watch)) or "''"
    wk = "date('now', '-7 day')"
    section("Results this week (your names)", nse.db.execute(
        f"SELECT f.symbol, s.data FROM results_filed f LEFT JOIN result_summary s ON s.key = f.key WHERE f.published >= {wk} AND f.symbol IN ({mine})",
        watch).fetchall(),
        lambda r: f"- {h(r[0])}: " + (lambda d: (f"{d['verdict']['label']}, revenue {pct(d.get('revenue_yoy'))}, PAT {pct(d.get('pat_yoy'))} YoY"
                                                 if d and d.get("verdict") else "filed"))(json.loads(r[1]) if r[1] else None))
    section("Red flags (your names)", nse.db.execute(
        f"SELECT symbol, label, severity FROM redflags WHERE published >= {wk} AND symbol IN ({mine}) ORDER BY published DESC LIMIT 10", watch).fetchall(),
        lambda r: f"- {h(r[0])}: {h(r[1])} ({h(r[2])})")
    section("Orders, capex and acquisitions (your names)", nse.db.execute(
        f"SELECT DISTINCT symbol, 'Order', value_cr, ratio FROM orders WHERE filed >= {wk} AND symbol IN ({mine}) "
        f"UNION ALL SELECT symbol, what, value_cr, ratio FROM growth WHERE kind IN ('CAPEX', 'ACQ') AND filed >= {wk} AND symbol IN ({mine})",
        watch + watch).fetchall(),
        lambda r: f"- {h(r[0])}: {h(r[1])}" + (f", Rs {inr(r[2], 0)} cr" if r[2] else " (value not stated)") + (f" ({r[3]:.0f}% of revenue)" if r[3] else ""))
    section("Insider trades (your names)", nse.db.execute(
        f"SELECT symbol, person, category, side, value FROM insider WHERE disclosed >= {wk} AND symbol IN ({mine}) ORDER BY value DESC LIMIT 8", watch).fetchall(),
        lambda r: f"- {h(r[0])}: {h((r[1] or '')[:34])} ({h(r[2])}) {h(r[3])} Rs {inr((r[4] or 0) / 1e7, 2)} cr")
    try:
        from . import mgmt
        mg = [m for m in mgmt.query(7)["items"] if m["mine"]]
        section("Management changes (your names)", mg[:8],
                lambda m: f"- {h(m['symbol'])}: {h(m['role_label'])} {'appointed' if m['action'] == 'IN' else 'left' if m['action'] == 'OUT' else 'changed'}"
                          + (f" ({h(m['person'])})" if m["person"] else ""))
    except Exception:
        pass

    section("Biggest order wins of the week", nse.db.execute(
        f"SELECT symbol, MAX(company), value_cr, MAX(ratio) FROM orders WHERE filed >= {wk} AND value_cr IS NOT NULL AND kind = 'ORDER' "
        "GROUP BY COALESCE(symbol, company), value_cr ORDER BY COALESCE(MAX(ratio), 0) DESC, value_cr DESC LIMIT 8").fetchall(),
        lambda r: f"- {h(r[0] or r[1][:30])}: Rs {inr(r[2], 0)} cr" + (f", {r[3]:.0f}% of annual revenue" if r[3] else ""))
    section("Capex and acquisitions of the week", nse.db.execute(
        f"SELECT symbol, company, what, value_cr, ratio FROM growth WHERE kind IN ('CAPEX', 'ACQ') AND filed >= {wk} "
        "ORDER BY COALESCE(ratio, 0) DESC, COALESCE(value_cr, 0) DESC LIMIT 8").fetchall(),
        lambda r: f"- {h(r[0] or r[1][:30])}: {h(r[2])}" + (f", Rs {inr(r[3], 0)} cr" if r[3] else "") + (f" ({r[4]:.0f}% of revenue)" if r[4] else ""))
    section("Promoter and director buying of the week", nse.db.execute(
        f"SELECT symbol, SUM(value) v FROM insider WHERE disclosed >= {wk} AND (lower(side) LIKE '%buy%' OR lower(side) LIKE '%purchase%') "
        "AND (lower(category) LIKE '%promoter%' OR lower(category) LIKE '%director%') GROUP BY symbol HAVING v > 0 ORDER BY v DESC LIMIT 8").fetchall(),
        lambda r: f"- {h(r[0])}: Rs {inr((r[1] or 0) / 1e7, 2)} cr")
    try:
        from . import ideas
        top = ideas.ranked()["top"][:8]
        section("Top idea scores now", top, lambda r: f"- +{r['score']} {h(r['symbol'])}: {h('; '.join(r['plus'][:2]))}")
    except Exception:
        pass
    return "\n\n".join(out)


async def run_forever() -> None:
    while True:
        now = datetime.now()
        key = "weekly:" + now.strftime("%Y-%m-%d")
        if now.weekday() == 5 and now.hour >= 10 and nse.cache_get(key, 86400 * 2) is None:
            nse.cache_put(key, 1)
            if notify.settings().get("weekly", True):
                try:
                    notify.send(await asyncio.to_thread(text), html=True)
                except Exception:
                    pass
        await asyncio.sleep(300)
