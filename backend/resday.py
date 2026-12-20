"""Results day: at 08:40 on a weekday, one Telegram message for your names whose board meets on results today, with the bar
each has to clear (last year's quarter grown at its own recent pace) and last quarter's margin."""
import asyncio
from datetime import datetime

from . import nse, notify


def today_list(mine_only: bool = False) -> list[dict]:
    from . import season
    day = datetime.now().strftime("%Y-%m-%d")
    watch = notify._watch()
    out = []
    for e in season.upcoming(0):
        if e["date"] != day:
            continue
        e["mine"] = e.get("symbol") in watch
        if mine_only and not e["mine"]:
            continue
        out.append(e)
    out.sort(key=lambda e: (not e["mine"], e.get("symbol") or ""))
    return out


def text(mine_only: bool = True) -> str | None:
    from . import season
    h, inr, pct = notify.h, notify.inr, notify.pct
    rows = today_list(mine_only)
    if not rows:
        return None
    out = [f"<b>RESULTS TODAY | {datetime.now():%a %d %b}</b>"]
    for e in rows:
        sym = e.get("symbol")
        b = season.bar(sym) if sym else None
        if not b:
            out.append(f"<b>{h(sym or e['company'][:30])}</b>: board meets today (no filed history to set a bar)")
            continue
        rk = "nii" if b["bank"] else "revenue"
        lines = [f"<b>{h(sym)}</b> reports {h(notify.fq(b['quarter']))} today"]
        if b.get(rk + "_bar") is not None:
            lines.append(f"{'NII' if b['bank'] else 'Revenue'} bar Rs {inr(b[rk + '_bar'])} cr (year-ago Rs {inr(b[rk + '_year_ago'])} cr, "
                         f"recent pace {pct(b[rk + '_trend_yoy'])} YoY)")
        if b.get("pat_bar") is not None:
            lines.append(f"PAT bar Rs {inr(b['pat_bar'])} cr (year-ago Rs {inr(b['pat_year_ago'])} cr, recent pace {pct(b['pat_trend_yoy'])})")
        if b.get("ebitda_m_last") is not None:
            lines.append(f"EBITDA margin last quarter {b['ebitda_m_last']:.1f}%, year-ago quarter "
                         + (f"{b['ebitda_m_year_ago']:.1f}%" if b.get("ebitda_m_year_ago") is not None else "n/a"))
        out.append("\n".join(lines))
    if not mine_only:
        return "\n\n".join(out[:40])
    out.append("<i>The verdict arrives here as soon as the figures are filed.</i>")
    return "\n\n".join(out)


async def run_forever() -> None:
    while True:
        now = datetime.now()
        key = "resday:" + now.strftime("%Y-%m-%d")
        if now.weekday() < 5 and (now.hour, now.minute) >= (8, 40) and now.hour < 12 and nse.cache_get(key, 86400) is None:
            nse.cache_put(key, 1)
            if notify.settings().get("resday", True):
                try:
                    msg = await asyncio.to_thread(text, True)
                    if msg:
                        notify.send(msg, html=True)
                except Exception:
                    pass
        await asyncio.sleep(120)
