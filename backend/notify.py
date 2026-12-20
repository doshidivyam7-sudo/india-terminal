"""Phone alerts through your own Telegram bot (free).

Set up once: create a bot with @BotFather in Telegram, paste its token into the terminal (TG),
then send your bot any message. The terminal learns your chat from that message and from then
on sends alerts there. Settings live in data/telegram.json.
"""
import asyncio
import json
import re
import time

import httpx

from . import nse

SETTINGS = nse.DATA_DIR / "telegram.json"
DEFAULTS = {"token": "", "chat_id": None, "filings": "watchlist", "results": "watchlist", "price_alerts": True, "flags": "smart", "orders": "all", "growth": "smart", "weekly": True, "gurus": True, "resday": True,
            "drhp": True, "social": False, "brief": True}
status = {"state": "not set up", "detail": "", "sent": 0, "bot": None, "last_error": None}
_queue: asyncio.Queue = asyncio.Queue(maxsize=500)


def settings() -> dict:
    from . import secret
    try:
        cfg = {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(DEFAULTS)
    try:
        cfg["token"] = secret.reveal(cfg.get("token") or "")
    except OSError:
        cfg["token"] = ""
    return cfg


def save(cfg: dict) -> None:
    from . import secret
    SETTINGS.write_text(json.dumps({**cfg, "token": secret.protect(cfg.get("token") or "")}, indent=2), encoding="utf-8")


def public() -> dict:
    cfg = settings()
    return {**status, **{k: v for k, v in cfg.items() if k != "token"}, "has_token": bool(cfg.get("token"))}


_watch_memo = {"at": 0.0, "set": set()}


def _watch() -> set:
    """Your watchlist, holdings and funnel names. Read at most every 20 s: it is asked for on every filing and result."""
    if time.time() - _watch_memo["at"] < 20:
        return _watch_memo["set"]
    rows = nse.db.execute("SELECT symbol FROM watchlist").fetchall()
    rows += nse.db.execute("SELECT symbol FROM holdings").fetchall()
    try:
        rows += nse.db.execute("SELECT symbol FROM funnel WHERE stage != 'DROP'").fetchall()
    except Exception:
        pass
    _watch_memo.update(at=time.time(), set={r[0] for r in rows})
    return _watch_memo["set"]


def send(text: str, html: bool = False) -> None:
    """Queue a message (silently dropped when Telegram is not set up). Long text is split."""
    cfg = settings()
    if not (cfg.get("token") and cfg.get("chat_id")):
        return
    for part in split(text):
        try:
            _queue.put_nowait((part, html))
        except asyncio.QueueFull:
            pass


async def send_photo(png: bytes, caption: str = "") -> bool:
    """A picture straight to the paired chat (charts)."""
    cfg = settings()
    if not (cfg.get("token") and cfg.get("chat_id")):
        return False
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(f"https://api.telegram.org/bot{cfg['token']}/sendPhoto", data={"chat_id": str(cfg["chat_id"]), "caption": caption[:1000]},
                             files={"photo": ("chart.png", png, "image/png")})
        if r.status_code == 200:
            status["sent"] += 1
        return r.status_code == 200
    except Exception:
        return False


def split(text: str, limit: int = 3800) -> list[str]:
    """Split on blank lines (never inside a <pre> block) so each piece fits one Telegram message."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if cur and len(cur) + len(block) + 2 > limit:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
        while len(cur) > limit:                       # a single oversized block
            parts.append(cur[:limit])
            cur = cur[limit:]
    if cur:
        parts.append(cur)
    return parts


def h(text) -> str:
    """Escape for Telegram HTML."""
    return str(text if text is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def inr(v, d: int = 0) -> str:
    """Indian digit grouping: 1,23,456.7"""
    if v is None:
        return "-"
    neg, v = v < 0, abs(v)
    whole, frac = (f"{v:.{d}f}".split(".") + [""])[:2]
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    out = ",".join(groups + [tail]) if groups else tail
    return ("-" if neg else "") + out + (f".{frac}" if d else "")


def pct(v, d: int = 1) -> str:
    return "-" if v is None else f"{v:+.{d}f}%"


def bp(v) -> str:
    return "-" if v is None else f"{v:+.0f}bp"


def fq(qe: str) -> str:
    """2026-09-30 -> Q2 FY27"""
    y, m = int(qe[:4]), int(qe[5:7])
    q = {6: 1, 9: 2, 12: 3, 3: 4}.get(m)
    fy = y + 1 if m > 3 else y
    return f"Q{q} FY{fy % 100:02d}" if q else qe


def result_text(symbol: str, qe: str | None = None, basis: str | None = None) -> str | None:
    """A results table with value, YoY and QoQ for the quarter (HTML for Telegram)."""
    from . import results
    b, rows = results._rows(symbol, basis)
    if not rows:
        return None
    i = next((k for k, x in enumerate(rows) if x["qe"] == qe), len(rows) - 1) if qe else len(rows) - 1
    r, prev = rows[i], rows[i - 1] if i > 0 else {}
    ly = next((x for x in rows if x["qe"][:4] == str(int(r["qe"][:4]) - 1) and x["qe"][5:] == r["qe"][5:]), {})

    def margin_change(cur, old):
        return None if cur is None or old is None else (cur - old) * 100

    lines = []
    if r["bank"]:
        spec = [("NII (Cr)", "nii", 0), ("PPOP (Cr)", "ppop", 0), ("Provisions (Cr)", "provisions", 0), ("PAT (Cr)", "pat", 0), ("EPS (Rs)", "eps", 2)]
    else:
        spec = [("Revenue (Cr)", "revenue", 0), ("EBITDA (Cr)", "ebitda", 0), ("PAT (Cr)", "pat", 0), ("EPS (Rs)", "eps", 2)]
    lines.append(f"{'':16}{'Value':>11}{'YoY':>9}{'QoQ':>9}")
    for label, key, d in spec:
        if r.get(key) is None:
            continue
        lines.append(f"{label:16}{inr(r.get(key), d):>11}{pct(r.get(key + '_yoy')):>9}{pct(r.get(key + '_qoq')):>9}")
    if not r["bank"]:
        for label, key in (("EBITDA margin", "ebitda_m"), ("PAT margin", "pat_m")):
            if r.get(key) is not None:
                lines.append(f"{label:16}{r[key]:>10.1f}%{bp(margin_change(r[key], ly.get(key))):>9}{bp(margin_change(r[key], prev.get(key))):>9}")
    head = f"<b>{h(symbol)} | {fq(r['qe'])} results</b> ({h(b)}, quarter to {r['qe']})"
    company = h(r.get("company") or "")
    return f"{head}\n{company}\n<pre>{chr(10).join(lines)}</pre>"



async def set_token(token: str) -> dict:
    token = token.strip()
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"https://api.telegram.org/bot{token}/getMe")
    if r.status_code != 200 or not r.json().get("ok"):
        return {"ok": False, "error": "Telegram did not accept that token. Copy it again from @BotFather (it looks like 123456789:AA…)."}
    cfg = settings()
    cfg.update(token=token, chat_id=None)
    save(cfg)
    status.update(bot=r.json()["result"].get("username"), state="waiting for your first message")
    return {"ok": True, "bot": status["bot"]}


# ---- what to tell you about --------------------------------------------------
def on_filing(symbol, company, summary, published, link="", source="NSE") -> None:
    from .results import is_result_filing
    if is_result_filing(summary):
        return                      # sent by on_result_filed instead
    mode = settings().get("filings")
    if mode == "off" or (mode == "watchlist" and symbol not in _watch()):
        return
    text = summary.replace(" | ", " - ")
    send(f"<b>{h(symbol or company)}</b> | NSE filing {published[11:16]}\n{h(text[:700])}", html=True)


def on_result(symbol, company, basis, qe) -> None:
    mode = settings().get("results")
    if mode == "off" or (mode == "watchlist" and symbol not in _watch()):
        return
    text = result_text(symbol, qe, basis)
    send(text or f"<b>{h(symbol)}</b> results filed ({h(basis)}, quarter to {qe})", html=True)


def on_result_filed(symbol, company, source, summary, link, published) -> None:
    mode = settings().get("results")
    if mode == "off" or (mode == "watchlist" and symbol not in _watch()):
        return
    text = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", summary.replace(" | ", " - "), flags=re.I)
    send(f"<b>RESULTS FILED | {h(symbol or company)}</b> ({h(source)}, {published[11:16]})\n{h(company)}\n{h(text[:300])}\n"
         f"Figures follow when the structured data is filed." + (f"\n<a href=\"{h(link)}\">Open the results PDF</a>" if link else ""), html=True)


def summary_text(symbol, company, source, link, published, d: dict) -> str | None:
    """A results alert: the verdict first, then figures, price move and what stands out (HTML)."""
    from . import react
    nl = chr(10)
    prev_col = "HoH" if d.get("months") == 6 else "QoQ"
    lines = []
    for label, key, dec in (("Revenue (Cr)", "revenue", 0), ("EBITDA (Cr)", "ebitda", 0), ("PAT (Cr)", "pat", 0), ("EPS (Rs)", "eps", 2)):
        v = d.get(key)
        if v is None:
            continue
        dec = 1 if dec == 0 and abs(v) < 100 else dec
        lines.append(f"{label:16}{inr(v, dec):>11}{pct(d.get(key + '_yoy')):>9}{pct(d.get(key + '_qoq')):>9}")
    if d.get("ebitda_m") is not None:
        lines.append(f"{'EBITDA margin':16}{d['ebitda_m']:>10.1f}%{bp(d.get('ebitda_m_yoy_bps')):>9}{bp(d.get('ebitda_m_qoq_bps')):>9}")
    points = d.get("highlights") or []
    if not lines and not points:
        return None
    v = d.get("verdict") or {}
    head = f"<b>RESULTS | {h(symbol or company)}" + (f" | {h(v['label'])}" if v.get("label") else "") + f"</b> ({h(source)}, {published[11:16]})"
    out = [head, h(company)]
    if v.get("why"):
        out.append(h("; ".join(v["why"])) + f" (judged against {h(v.get('against', ''))})")
    if d.get("period"):
        out.append(f"{h(d['period'])}, {h(d.get('basis') or 'basis not stated')}")
    if lines:
        head_row = f"{'':16}{'Value':>11}{'YoY':>9}{prev_col:>9}"
        out.append("<pre>" + nl.join([head_row] + lines) + "</pre>")
    px = react.reaction(symbol, published) if symbol else None
    if px and px.get("last"):
        line = f"Price {inr(px['last'], 2)}" + (f" (day {pct(px['day'])})" if px.get("day") is not None else "")
        if px.get("traded") and px.get("since") is not None:
            line += f", {pct(px['since'])} since the filing"
        out.append(line)
    if d.get("checks"):
        out.append("CHECK THE PDF: " + h("; ".join(d["checks"])))
    out += ["- " + h(x.get("point") if isinstance(x, dict) else x) for x in points]
    if d.get("source") == "table":
        out.append("Figures read from the results table; they add up. Highlights follow." if d.get("hl_pending") else "Figures read from the results table; they add up.")
    else:
        out.append(("Scanned PDF, read by OCR and the local model." if d.get("ocr") else "Read from the PDF by the local model.") + " Verify before acting.")
    if link:
        out.append(f'<a href="{h(link)}">Open the results PDF</a>')
    return nl.join(out)


def on_summary(symbol, company, source, link, published, d: dict) -> None:
    mode = settings().get("results")
    if mode == "off" or (mode == "watchlist" and symbol not in _watch()):
        return
    text = summary_text(symbol, company, source, link, published, d)
    if text:
        send(text, html=True)


def on_highlights(symbol, company, source, link, published, d: dict) -> None:
    """Highlights that arrive after the figures were sent: only for your own names, to keep the chat quiet."""
    if settings().get("results") == "off" or symbol not in _watch():
        return
    points = d.get("highlights") or []
    if points:
        send(chr(10).join([f"<b>{h(symbol or company)} | what stands out</b>"] + ["- " + h(x.get("point") if isinstance(x, dict) else x) for x in points]), html=True)


def on_flag(flag: dict) -> None:
    """Red flags: every one on your names; for other companies only the serious ones (setting "flags": smart|all|watchlist|off)."""
    mode = settings().get("flags", "smart")
    mine = flag.get("symbol") in _watch()
    if mode == "off" or (mode == "watchlist" and not mine) or (mode == "smart" and not mine and flag.get("severity") != "HIGH"):
        return
    if flag.get("severity") == "GOOD":
        return
    who = flag.get("symbol") or flag.get("company") or ""
    link = f'\n<a href="{h(flag["link"])}">Open the filing</a>' if flag.get("link") else ""
    send(f"<b>RED FLAG | {h(who)} | {h(flag.get('label', ''))}</b>{' (your name)' if mine else ''}\n{h(flag.get('company') or '')}\n"
         f"{h((flag.get('detail') or '')[:300])}{link}", html=True)


def on_holding(kind: str, d: dict) -> None:
    """Ownership events: new shareholding on your names, pledges rising, deals and SAST disclosures in your names."""
    watch = _watch()
    sym = d.get("symbol")
    if kind == "shp" and sym in watch:
        parts = []
        for k, label in (("promoter", "Promoters"), ("fpi", "FPIs"), ("dii", "DIIs"), ("mf", "Mutual funds"), ("retail", "Retail")):
            if d.get(k) is not None:
                parts.append(f"{label:13}{d[k]:>7.2f}%{(d.get(k + '_chg') or 0):>+8.2f}pp")
        new = ", ".join(f"{x['name'][:40]} {x['pct']:.2f}%" for x in (d.get("new_holders") or [])[:4])
        gone = ", ".join(x["name"][:40] for x in (d.get("exited") or [])[:4])
        send(f"<b>SHAREHOLDING | {h(sym)}</b> (quarter to {h(d.get('qe'))}, against {h(d.get('prev_qe'))})\n<pre>{h(chr(10).join(parts))}</pre>"
             + (f"\nNew 1%+ holders: {h(new)}" if new else "") + (f"\nNo longer above 1%: {h(gone)}" if gone else ""), html=True)
    elif kind == "pledge" and (sym in watch or (d.get("now") or 0) - (d.get("before") or 0) >= 10):
        send(f"<b>PLEDGE UP | {h(sym or d.get('company'))}</b>\nPromoter shares pledged: {d.get('before')}% ({h(d.get('before_asof'))}) to "
             f"{d.get('now')}% ({h(d.get('asof'))})", html=True)
    elif kind == "deal" and sym in watch:
        val = (d.get("qty") or 0) * (d.get("price") or 0) / 1e7
        send(f"<b>{h(d.get('kind'))} DEAL | {h(sym)}</b>\n{h(d.get('client'))} {h((d.get('side') or '').lower())}s {inr(d.get('qty'))} shares at "
             f"Rs {inr(d.get('price'), 2)} (Rs {inr(val, 1)} cr), {h(d.get('date'))}", html=True)


def on_breaker(b: dict, before: str) -> None:
    from . import breakers
    label, unit = breakers.METRICS.get(b["metric"], (b["metric"], ""))
    if b["state"] == "BROKEN":
        send(f"<b>THESIS BREAKER HIT | {h(b['symbol'])}</b>\n{h(label)} is {b['last_value']:.2f}{h(unit)} ({h(b.get('last_asof') or '')}); "
             f"your line was {h(b['op'])} {b['value']:g}{h(unit)}." + (f"\nYour note: {h(b['note'])}" if b.get("note") else ""), html=True)
    elif before == "BROKEN" and b["state"] == "holding":
        send(f"<b>THESIS BREAKER CLEARED | {h(b['symbol'])}</b>\n{h(label)} is back at {b['last_value']:.2f}{h(unit)} ({h(b.get('last_asof') or '')}).", html=True)


def on_order(ev: dict) -> None:
    """Order wins and MoUs, as they are filed (setting "orders": all | watchlist | off)."""
    mode = settings().get("orders", "all")
    if mode == "off" or (mode == "watchlist" and ev.get("symbol") not in _watch()):
        return
    who = ev.get("symbol") or ev.get("company") or ""
    kind = "MOU" if ev.get("kind") == "MOU" else "ORDER WIN"
    lines = [f"<b>{kind} | {h(who)}</b>" + (" (your name)" if ev.get("symbol") in _watch() else ""), h(ev.get("company") or "")]
    if ev.get("value_cr"):
        size = f"Value Rs {inr(ev['value_cr'], 1 if ev['value_cr'] < 100 else 0)} cr"
        if ev.get("ratio") is not None:
            size += f" = {ev['ratio']:.1f}% of annual revenue (Rs {inr(ev['ttm_rev_cr'])} cr, last four quarters)"
        lines.append(size + (f" ({h(ev['note'])})" if ev.get("note") else ""))
    else:
        lines.append("Value not stated in the filing")
    if ev.get("summary"):
        lines.append(h(ev["summary"][:220]))
    if ev.get("snippet"):
        lines.append(f"<i>{h(ev['snippet'][:220])}</i>")
    if ev.get("link"):
        lines.append(f'<a href="{h(ev["link"])}">Open the filing</a>')
    send("\n".join(lines), html=True)


def on_growth(ev: dict) -> None:
    """Capex and acquisitions. "smart" (default): any on your names, elsewhere only when the amount is 10% or more of annual
    revenue or Rs 500 crore and up. "all" | "watchlist" | "off" also work."""
    mode = settings().get("growth", "smart")
    mine = ev.get("symbol") in _watch()
    if mode == "off" or (mode == "watchlist" and not mine):
        return
    if mode == "smart" and not mine and not ((ev.get("ratio") or 0) >= 10 or (ev.get("value_cr") or 0) >= 500):
        return
    who = ev.get("symbol") or ev.get("company") or ""
    lines = [f"<b>{'CAPEX' if ev.get('kind') == 'CAPEX' else 'ACQUISITION'} | {h(who)}</b>" + (" (your name)" if mine else ""),
             h(ev.get("what") or "")]
    if ev.get("value_cr"):
        size = f"Amount Rs {inr(ev['value_cr'], 1 if ev['value_cr'] < 100 else 0)} cr"
        if ev.get("ratio") is not None:
            size += f" = {ev['ratio']:.1f}% of annual revenue"
        lines.append(size)
    if ev.get("summary"):
        lines.append(h(ev["summary"][:240]))
    if ev.get("link"):
        lines.append(f'<a href="{h(ev["link"])}">Open the filing</a>')
    send("\n".join(lines), html=True)


def on_insider(ev: dict) -> None:
    """Insider trades: any on your names; elsewhere, promoter or director market buys of Rs 5 crore or more."""
    from . import insider
    side = (ev.get("side") or "").lower()
    buy = "buy" in side or "purchase" in side or "acqui" in side
    val_cr = (ev.get("value") or 0) / 1e7
    cat = (ev.get("category") or "").lower()
    big = buy and ("promoter" in cat or "director" in cat) and val_cr >= insider.BIG_BUY_CR
    if ev.get("symbol") not in _watch() and not big:
        return
    send(f"<b>INSIDER {'BUY' if buy else 'SELL' if 'sell' in side or 'sale' in side else h(side.upper()[:12])} | {h(ev.get('symbol'))}</b>\n"
         f"{h(ev.get('person'))} ({h(ev.get('category'))}) {h(ev.get('mode') or '')}: {inr(ev.get('qty'))} shares, Rs {inr(val_cr, 2)} cr\n"
         f"Holding {ev.get('before_pct')}% to {ev.get('after_pct')}%, traded {h(ev.get('traded_from'))} to {h(ev.get('traded_to'))}", html=True)


def on_funding(ev: dict) -> None:
    """Fund raising on your names, and any promoter warrant or preferential issue above 5% dilution."""
    mine = ev.get("symbol") in _watch()
    if not mine and not ((ev.get("dilution_pct") or 0) >= 5 and ev.get("kind") in ("PREFERENTIAL", "WARRANTS", "QIP")):
        return
    bits = [h(ev.get("kind")), h(ev.get("stage"))]
    if ev.get("amount_cr"):
        bits.append(f"Rs {inr(ev['amount_cr'], 0)} cr")
    if ev.get("dilution_pct"):
        bits.append(f"{ev['dilution_pct']:.1f}% dilution")
    if ev.get("promoter"):
        bits.append("promoter group involved")
    send(f"<b>FUND RAISING | {h(ev.get('symbol') or ev.get('company'))}</b>\n" + ", ".join(bits) + f"\n{h((ev.get('detail') or '')[:250])}", html=True)


def on_fda(ev: dict) -> None:
    send(f"<b>US FDA RECALL | {h(ev.get('symbol'))}</b> ({h(ev.get('classification'))})\n{h(ev.get('firm'))}\n"
         f"{h((ev.get('reason') or '')[:200])}\n{h((ev.get('product') or '')[:150])}", html=True)


def on_price_alert(symbol, op, level, price) -> None:
    if settings().get("price_alerts"):
        send(f"PRICE ALERT | {symbol} {'rose above' if op == '>' else 'fell below'} {inr(level, 2)} - now {inr(price, 2)}")


def on_offer_doc(company, doc_type) -> None:
    if settings().get("drhp"):
        send(f"NEW ON SEBI | {company} - {doc_type}")


# ---- the sender ---------------------------------------------------------------
async def run_forever() -> None:
    async with httpx.AsyncClient(timeout=25) as c:
        while True:
            cfg = settings()
            token = cfg.get("token")
            if not token:
                status.update(state="not set up")
                await asyncio.sleep(5)
                continue
            base = f"https://api.telegram.org/bot{token}"
            if not cfg.get("chat_id"):
                # learn the chat from the first message you send the bot
                try:
                    r = await c.get(f"{base}/getUpdates", params={"timeout": 0})
                    for u in reversed(r.json().get("result", [])):
                        chat = (u.get("message") or {}).get("chat")
                        if chat:
                            cfg["chat_id"] = chat["id"]
                            save(cfg)
                            await c.post(f"{base}/sendMessage", json={"chat_id": chat["id"], "text": "India Terminal is connected. Alerts will arrive here."})
                            break
                    status.update(state="waiting for your first message" if not cfg.get("chat_id") else "live")
                except Exception as exc:
                    status["last_error"] = type(exc).__name__
                await asyncio.sleep(3)
                continue
            status["state"] = "live"
            try:
                text, html = await asyncio.wait_for(_queue.get(), timeout=10)
            except asyncio.TimeoutError:
                continue
            try:
                payload = {"chat_id": cfg["chat_id"], "text": text, "disable_web_page_preview": True}
                if html:
                    payload["parse_mode"] = "HTML"
                r = await c.post(f"{base}/sendMessage", json=payload)
                if r.status_code == 400 and html:               # bad markup: send it as plain text
                    payload.pop("parse_mode")
                    r = await c.post(f"{base}/sendMessage", json=payload)
                if r.status_code == 429:
                    await asyncio.sleep(float(r.json().get("parameters", {}).get("retry_after", 5)))
                    await _queue.put((text, html))
                elif r.status_code == 200:
                    status["sent"] += 1
                    status["last_error"] = None
                else:
                    status["last_error"] = f"Telegram {r.status_code}"
            except Exception as exc:
                status["last_error"] = type(exc).__name__
            await asyncio.sleep(1.1)          # stay under Telegram's per-chat rate limit
