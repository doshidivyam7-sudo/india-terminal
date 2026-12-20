"""Tells you on Telegram when part of the terminal stops working, when it recovers, and (after a restart)
how long the terminal was off. A check has to fail twice in a row before it raises an alert."""
import asyncio
import time
from datetime import datetime

from . import ai, filings, news, notify, nse, react, results, rsum, yahoo

HEARTBEAT = nse.DATA_DIR / "heartbeat.txt"
state: dict[str, dict] = {}        # check name -> {"bad": consecutive failures, "alerted": bool, "detail": str}
started = time.time()
_reading = {"name": None, "since": 0.0}


def _age(ts) -> float:
    return 1e9 if not ts else time.time() - ts


def _span(seconds: float) -> str:
    if seconds > 1e8:
        return "never (still starting)"
    m = int(seconds // 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"


_net = {"ok": True, "at": 0.0}


async def _internet() -> bool:
    if time.time() - _net["at"] < 50:
        return _net["ok"]
    import httpx
    ok = False
    for url in ("https://www.google.com/generate_204", "https://1.1.1.1/"):
        try:
            async with httpx.AsyncClient(timeout=6) as c:
                await c.get(url)
            ok = True
            break
        except Exception:
            continue
    _net.update(ok=ok, at=time.time())
    return ok


async def checks() -> list[tuple[str, bool, str]]:
    """(what, working, detail) for every moving part."""
    up = time.time() - started
    out = []
    net = await _internet()
    out.append(("Internet", net, "connected" if net else "this computer cannot reach the internet"))
    if not net:
        up = 1e9                                    # nothing else can work: no start-up grace
    fs = filings.status
    age = _age(fs.get("api_ok_at"))
    failing = str(fs.get("api_state", "")).endswith(("Error", "Timeout")) and age > 240
    out.append(("NSE filings", (age < 240 or up < 120) and not failing, f"last good read {_span(age)} ago ({fs.get('api_state', 'starting')})" if age < 1e8 else str(fs.get("api_state", "not started"))))
    age = _age(fs.get("bse_ok_at"))
    out.append(("BSE filings", age < 420 or up < 180, f"last good read {_span(age)} ago ({fs.get('bse_state', 'starting')})" if age < 1e8 else str(fs.get("bse_state", "not started"))))
    age = _age(results.status.get("last_poll"))
    err = results.status.get("last_error")
    out.append(("NSE results figures", (age < 420 and not err) or up < 180, f"error {err}" if err else f"last check {_span(age)} ago"))
    age = _age(news.status.get("last_poll"))
    out.append(("News wire", age < 1500 or up < 600, f"last update {_span(age)} ago".replace("never (still starting) ago", "not yet (still starting)")))
    st = await ai.status()
    out.append(("Local model (Ollama)", st["reachable"] and st["model_present"],
                "running" if st["reachable"] and st["model_present"] else "Ollama is not running" if not st["reachable"] else f"{st['model']} is not installed"))
    cur = rsum.status.get("current")
    if cur != _reading["name"]:
        _reading.update(name=cur, since=time.time())
    stuck = bool(cur) and time.time() - _reading["since"] > 25 * 60
    out.append(("Results reader", not stuck, f"stuck on {cur} for {_span(time.time() - _reading['since'])}" if stuck else "working"))
    if yahoo.market_open():
        age = _age(react.status.get("ok_at"))
        out.append(("Live prices", age < 900 or up < 300, f"last update {_span(age)} ago".replace("never (still starting) ago", "not yet (still starting)") + (f" ({react.status['error']})" if react.status.get("error") else "")))
    from . import groww
    gs = groww.public()
    if gs["configured"]:
        out.append(("Groww live prices", gs["state"] == "live" and (not yahoo.market_open() or _age(gs.get("last")) < 120),
                    gs["state"] + (f" ({gs['error']})" if gs.get("error") else f", {gs.get('symbols', 0)} names") ))
    tg = notify.status.get("last_error")
    out.append(("Telegram", notify.status.get("state") == "live", notify.status.get("state", "") + (f" ({tg})" if tg else "")))
    return out


async def report() -> str:
    rows = await checks()
    bad = [r for r in rows if not r[1]]
    head = "<b>TERMINAL STATUS | all parts working</b>" if not bad else f"<b>TERMINAL STATUS | {len(bad)} problem{'s' if len(bad) > 1 else ''}</b>"
    lines = [head, f"Running for {_span(time.time() - started)}"]
    lines += [f"{'OK ' if ok else 'DOWN'}  {notify.h(name)}: {notify.h(detail)}" for name, ok, detail in rows]
    q = rsum.status
    lines.append(f"Results read since start: {q.get('fast', 0)} by the table reader, {q.get('done', 0)} by the model")
    return "\n".join(lines)


async def run_forever() -> None:
    # how long was the terminal off before this start?
    try:
        last = float(HEARTBEAT.read_text().strip())
        gap = time.time() - last
        if gap > 300:
            a = datetime.fromtimestamp(last).strftime("%d %b %H:%M")
            b = datetime.now().strftime("%d %b %H:%M")
            notify.send(f"<b>TERMINAL BACK ONLINE</b>\nIt was off from {a} to {b} ({_span(gap)}). Nothing was watched in that time. "
                        f"Filings from the gap are being picked up from the exchange lists now; alerts for them may arrive late or not at all.", html=True)
    except (OSError, ValueError):
        pass
    await asyncio.sleep(90)
    morning_sent = None
    while True:
        try:
            HEARTBEAT.write_text(str(time.time()))
            for name, ok, detail in await checks():
                s = state.setdefault(name, {"bad": 0, "alerted": False, "detail": ""})
                s["detail"] = detail
                if ok:
                    if s["alerted"] and name != "Telegram":
                        notify.send(f"<b>RECOVERED | {notify.h(name)}</b>\n{notify.h(detail)}", html=True)
                    s.update(bad=0, alerted=False)
                else:
                    s["bad"] += 1
                    if s["bad"] >= 2 and not s["alerted"] and name != "Telegram":
                        s["alerted"] = True
                        notify.send(f"<b>PROBLEM | {notify.h(name)}</b>\n{notify.h(detail)}\nThe terminal keeps retrying; you will get a message when it recovers.", html=True)
            now = datetime.now()
            if now.weekday() < 5 and (now.hour, now.minute) >= (8, 40) and now.hour < 9 and morning_sent != now.date():
                morning_sent = now.date()
                notify.send(await report(), html=True)
        except Exception:
            pass
        await asyncio.sleep(60)
