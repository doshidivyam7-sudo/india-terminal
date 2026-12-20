"""The evening wrap: one Telegram message after the close on weekdays (16:15) with what happened today in your names
and the day's biggest order wins, MoUs, insider buys and serious red flags across the market."""
import asyncio
import json
import time
from datetime import datetime

from . import nse, notify


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def text() -> str:
    h, inr, pct = notify.h, notify.inr, notify.pct
    watch = notify._watch()
    day = _today()
    out = [f"<b>EVENING WRAP | {datetime.now().strftime('%a %d %b %Y')}</b>"]

    # your names: price, then anything filed today
    try:
        from . import react, universe
        px = {r["symbol"]: r for r in universe.rows()}
        lines = []
        for s in sorted(watch):
            q = react.quote(s) or px.get(s) or {}
            if q.get("last") is not None:
                lines.append(f"{s:12}{inr(q['last'], 2):>11}{pct(q.get('chg')):>9}")
        if lines:
            out.append("<b>Your names</b>\n<pre>" + h("\n".join(lines)) + "</pre>")
    except Exception:
        pass

    def section(title, rows, fmt):
        if rows:
            out.append(f"<b>{title}</b>\n" + "\n".join(fmt(r) for r in rows))

    mine = ",".join("?" * len(watch)) or "''"
    args = tuple(sorted(watch))
    section("Results filed today (your names)", nse.db.execute(
        f"SELECT f.symbol, s.data FROM results_filed f LEFT JOIN result_summary s ON s.key = f.key WHERE substr(f.published, 1, 10) = ? AND f.symbol IN ({mine})",
        (day, *args)).fetchall(),
        lambda r: f"- {h(r[0])}: " + (lambda d: (f"{d['verdict']['label']}, revenue {pct(d.get('revenue_yoy'))} YoY, PAT {pct(d.get('pat_yoy'))} YoY"
                                                 if d and d.get("verdict") else "filed, figures pending"))(json.loads(r[1]) if r[1] else None))
    section("Red flags today (your names)", nse.db.execute(
        f"SELECT symbol, label, severity FROM redflags WHERE substr(published, 1, 10) = ? AND symbol IN ({mine})", (day, *args)).fetchall(),
        lambda r: f"- {h(r[0])}: {h(r[1])} ({h(r[2])})")
    section("Insider trades disclosed today (your names)", nse.db.execute(
        f"SELECT symbol, person, category, side, value FROM insider WHERE substr(disclosed, 1, 10) = ? AND symbol IN ({mine})", (day, *args)).fetchall(),
        lambda r: f"- {h(r[0])}: {h(r[1])} ({h(r[2])}) {h(r[3])} Rs {inr((r[4] or 0) / 1e7, 2)} cr")
    section("Bulk and block deals today (your names)", nse.db.execute(
        f"SELECT symbol, client, side, qty, price FROM deals WHERE date = ? AND symbol IN ({mine})", (day, *args)).fetchall(),
        lambda r: f"- {h(r[0])}: {h(r[1])} {h((r[2] or '').lower())} Rs {inr((r[3] or 0) * (r[4] or 0) / 1e7, 1)} cr")

    # the market
    section("Biggest order wins and MoUs today", nse.db.execute(
        "SELECT symbol, company, kind, value_cr, ratio FROM orders WHERE substr(filed, 1, 10) = ? AND value_cr IS NOT NULL "
        "ORDER BY COALESCE(ratio, 0) DESC, value_cr DESC LIMIT 8", (day,)).fetchall(),
        lambda r: f"- {h(r[0] or r[1][:30])} ({'MoU' if r[2] == 'MOU' else 'order'}): Rs {inr(r[3], 0)} cr" + (f", {r[4]:.0f}% of annual revenue" if r[4] else ""))
    section("Promoter and director buying disclosed today", nse.db.execute(
        "SELECT symbol, person, value FROM insider WHERE substr(disclosed, 1, 10) = ? AND (lower(side) LIKE '%buy%' OR lower(side) LIKE '%purchase%') "
        "AND (lower(category) LIKE '%promoter%' OR lower(category) LIKE '%director%') AND value > 0 ORDER BY value DESC LIMIT 6", (day,)).fetchall(),
        lambda r: f"- {h(r[0])}: {h(r[1][:40])} Rs {inr((r[2] or 0) / 1e7, 2)} cr")
    section("Serious red flags today", nse.db.execute(
        "SELECT symbol, company, label FROM redflags WHERE substr(published, 1, 10) = ? AND severity = 'HIGH' ORDER BY published DESC LIMIT 10", (day,)).fetchall(),
        lambda r: f"- {h(r[0] or r[1][:30])}: {h(r[2])}")
    section("Fund raising today", nse.db.execute(
        "SELECT symbol, company, kind, stage, amount_cr, dilution_pct FROM funding WHERE substr(filed, 1, 10) = ? AND kind IS NOT NULL LIMIT 8", (day,)).fetchall(),
        lambda r: f"- {h(r[0] or r[1][:30])}: {h(r[2])} {h(r[3])}" + (f", Rs {inr(r[4], 0)} cr" if r[4] else "") + (f", {r[5]:.1f}% dilution" if r[5] else ""))
    if len(out) == 1:
        out.append("A quiet day: nothing filed on your names.")
    return "\n\n".join(out)


async def run_forever() -> None:
    while True:
        now = datetime.now()
        if now.weekday() < 5 and (now.hour, now.minute) >= (16, 15) and now.hour < 18 and nse.cache_get("wrap:" + _today(), 86400) is None:
            nse.cache_put("wrap:" + _today(), 1)
            if notify.settings().get("wrap", True):
                try:
                    notify.send(await asyncio.to_thread(text), html=True)
                except Exception:
                    pass
        await asyncio.sleep(60)
