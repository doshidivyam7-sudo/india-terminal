"""Market pulse on your names: a Telegram message when one moves 4%, 7% or 10% in a day, or reaches a new 52-week
high or low. Checked every five minutes in market hours; each level fires once a day."""
import asyncio
import time
from datetime import datetime

from . import nse

status = {"last": None, "fired_today": 0}
LEVELS = (4, 7, 10)


def snapshot() -> list[dict]:
    """Your names right now: price, day move, distance from the 52-week high and low."""
    from . import notify, react, universe
    px = {r["symbol"]: r for r in universe.rows()}
    out = []
    for sym in sorted(notify._watch()):
        q = react.quote(sym) or {}
        p = px.get(sym) or {}
        last = q.get("last") or p.get("last")
        chg = q.get("chg") if q.get("chg") is not None else p.get("chg")
        hi, lo = p.get("hi52"), p.get("lo52")
        out.append({"symbol": sym, "last": last, "chg": chg, "hi52": hi, "lo52": lo,
                    "from_hi": round((last / hi - 1) * 100, 2) if last and hi else None,
                    "from_lo": round((last / lo - 1) * 100, 2) if last and lo else None,
                    "new_high": bool(last and hi and last >= hi), "new_low": bool(last and lo and last <= lo),
                    "fired": [k.split(":")[-1] for (k,) in nse.db.execute("SELECT key FROM cache WHERE key LIKE ?",
                                                                            (f"pulse:{datetime.now():%Y%m%d}:{sym}:%",)).fetchall()]})
    out.sort(key=lambda r: -abs(r["chg"] or 0))
    return out


def _why(sym: str) -> str:
    try:
        from . import why
        return why.line(sym)
    except Exception:
        return ""


def check() -> list[str]:
    from . import notify
    day = f"{datetime.now():%Y%m%d}"
    msgs = []
    for r in snapshot():
        sym, chg = r["symbol"], r["chg"]
        if chg is not None:
            for lvl in LEVELS:
                if abs(chg) >= lvl and nse.cache_get(f"pulse:{day}:{sym}:{lvl if chg > 0 else -lvl}", 86400) is None:
                    nse.cache_put(f"pulse:{day}:{sym}:{lvl if chg > 0 else -lvl}", 1)
                    if lvl == max(x for x in LEVELS if abs(chg) >= x):      # one message for the biggest level crossed
                        msgs.append(f"<b>MOVE | {notify.h(sym)} {'+' if chg > 0 else ''}{chg:.1f}% today</b>\nNow Rs {notify.inr(r['last'], 2)}"
                                    + (f", {r['from_hi']:+.1f}% from its 52-week high" if r.get("from_hi") is not None else "")
                                    + "\n" + notify.h(_why(sym)))
        for flag, word in (("new_high", "52-WEEK HIGH"), ("new_low", "52-WEEK LOW")):
            if r[flag] and nse.cache_get(f"pulse:{day}:{sym}:{flag}", 86400) is None:
                nse.cache_put(f"pulse:{day}:{sym}:{flag}", 1)
                msgs.append(f"<b>{word} | {notify.h(sym)}</b>\nRs {notify.inr(r['last'], 2)} ({'+' if (r['chg'] or 0) > 0 else ''}{(r['chg'] or 0):.1f}% today)")
    for m in msgs:
        notify.send(m, html=True)
    try:
        from . import volx
        msgs += volx.check()                       # your names trading at 3x their usual volume
    except Exception:
        pass
    status["fired_today"] += len(msgs)
    return msgs


async def run_forever() -> None:
    from . import yahoo
    await asyncio.sleep(180)
    while True:
        try:
            if yahoo.market_open():
                await asyncio.to_thread(check)
                status["last"] = time.time()
        except Exception:
            pass
        await asyncio.sleep(300)
