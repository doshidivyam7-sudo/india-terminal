"""Unusual volume: shares trading at a multiple of their normal daily volume, with the day's move and the likely reason.
Your names at 3x or more go to Telegram once a day."""
import time
from datetime import datetime

from . import nse


def _pace() -> float:
    """How much of a trading day has gone (09:15 to 15:30), so a half-day's volume is compared fairly."""
    now = datetime.now()
    mins = (now.hour * 60 + now.minute) - (9 * 60 + 15)
    if now.weekday() >= 5 or mins >= 375 or mins <= 0:
        return 1.0
    return max(0.15, mins / 375)


def spikes(min_ratio: float = 2.5, limit: int = 60) -> dict:
    from . import notify, universe, why
    watch = notify._watch()
    pace = _pace()
    rows = []
    for r in universe.rows():
        vr = r.get("vol_ratio")
        if vr is None:
            continue
        adj = vr / pace                              # full-day equivalent
        if adj >= min_ratio and (r.get("turnover") or 0) >= 2:      # at least Rs 2 cr traded, so tiny prints do not crowd the list
            rows.append({"symbol": r["symbol"], "name": r.get("name"), "industry": r.get("industry"), "last": r.get("last"), "chg": r.get("chg"),
                         "vol_x": round(adj, 1), "turnover": r.get("turnover"), "from_hi": r.get("from_hi"), "mine": r["symbol"] in watch})
    rows.sort(key=lambda x: -x["vol_x"])
    rows = rows[:limit]
    for x in rows:
        x["why"] = why.line(x["symbol"])
    return {"items": rows, "pace": round(pace, 2)}


def check() -> list[str]:
    from . import notify
    day = datetime.now().strftime("%Y%m%d")
    msgs = []
    for x in spikes(3.0, 200)["items"]:
        if not x["mine"] or nse.cache_get(f"volx:{day}:{x['symbol']}", 86400) is not None:
            continue
        nse.cache_put(f"volx:{day}:{x['symbol']}", time.time())
        msgs.append(f"<b>VOLUME | {notify.h(x['symbol'])} trading {x['vol_x']:.1f}x its usual volume</b>\n"
                    f"Rs {notify.inr(x['last'], 2)} ({(x['chg'] or 0):+.1f}% today), Rs {notify.inr(x['turnover'], 0)} cr traded\n{notify.h(x['why'])}")
    for m in msgs:
        notify.send(m, html=True)
    return msgs
