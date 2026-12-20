"""Ask the terminal from your phone. Messages you send your Telegram bot are read the same way the
command bar reads them ("sbi results", "kwality pharma", "alert lt above 4000", "buyback") and answered in
the chat. Only the chat the terminal is paired with is answered."""
import asyncio
import time
import re

import httpx

from . import filings, news, notify, nse, omni, personal, react, research, results, rsum, watchdog

HELP = """<b>Ask the terminal</b>
Send plain words. Examples:
- sbi results
- kwality pharma (price, verdict on the last results, latest filings)
- hdfc bank filings
- infy vs tcs
- alert lt above 4000
- add piccadily
- results today
- buyback (searches every filing)
- news adani
- watchlist
- brief
- status
- ask sbi what is the NIM guidance
- prep inox india (questions for the next concall)
- changes infy (what changed between the last two concalls)
- ideas (today's top-scoring companies)
- why (big movers and the likely reason), why tata steel
- week (the weekly digest now)
- chart bbl, chart infy 3y (a price chart picture)
- gurus, guru kacholia (super-investor holdings and moves)
- today (results board meetings today), volume (unusual volume now)
- or paste any filing PDF link for a summary"""


def _name(sym: str) -> str:
    return next((n for s, n in __import__("backend.universe", fromlist=["master"]).master if s == sym), sym)


async def _price(sym: str) -> dict | None:
    q = react.quote(sym)
    if not q:
        react.want(sym)
        try:
            got = await asyncio.to_thread(react._download, [sym])
            react._bars.update(got)
        except Exception:
            pass
        q = react.quote(sym)
    return q


def _px_line(q: dict | None) -> str:
    if not q or q.get("last") is None:
        return "Price not available"
    return f"Price {notify.inr(q['last'], 2)}" + (f" (day {notify.pct(q['chg'])})" if q.get("chg") is not None else "")


def _filing_lines(items: list[dict], n: int = 5, with_name: bool = False) -> list[str]:
    out = []
    for f in items[:n]:
        text = re.sub(r"^BSE \d+ \| ", "", f.get("summary") or "")
        text = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", text, flags=re.I).replace(" | ", " - ")[:150]
        who = f"{notify.h(f.get('symbol') or (f.get('company') or '')[:22])} " if with_name else ""
        link = f' <a href="{notify.h(f["link"])}">PDF</a>' if f.get("link") else ""
        out.append(f"{f['published'][5:16]} {who}{notify.h(text)}{link}")
    return out


def _last_summary(sym: str) -> dict | None:
    row = nse.db.execute(
        "SELECT f.company, f.source, f.link, f.published, s.data FROM results_filed f JOIN result_summary s ON s.key = f.key "
        "WHERE f.symbol = ? AND s.data IS NOT NULL ORDER BY f.published DESC LIMIT 1", (sym,)).fetchone()
    if not row:
        return None
    import json
    return {"company": row[0], "source": row[1], "link": row[2], "published": row[3], "data": json.loads(row[4])}


async def _company_card(sym: str) -> str:
    q = await _price(sym)
    lines = [f"<b>{notify.h(sym)}</b> {notify.h(_name(sym))}", _px_line(q)]
    s = _last_summary(sym)
    if s:
        d, v = s["data"], s["data"].get("verdict") or {}
        bit = f"Last results ({s['published'][:10]}): " + (v.get("label") or "filed")
        if d.get("revenue") is not None:
            bit += f"; revenue {notify.inr(d['revenue'], 1 if abs(d['revenue']) < 100 else 0)} cr ({notify.pct(d.get('revenue_yoy'))} YoY)"
        if d.get("pat") is not None:
            bit += f", PAT {notify.inr(d['pat'], 1 if abs(d['pat']) < 100 else 0)} cr ({notify.pct(d.get('pat_yoy'))} YoY)"
        lines.append(notify.h(bit))
        px = react.reaction(sym, s["published"])
        if px and px.get("traded") and px.get("since") is not None:
            lines.append(f"{notify.pct(px['since'])} since those results were filed")
    f = filings.query([sym], None, 4)["items"]
    if f:
        lines.append("Latest filings:")
        lines += _filing_lines(f, 4)
    lines.append(f"More: send “{sym.lower()} results” or “{sym.lower()} filings”")
    return "\n".join(lines)


async def _summarise_link(url: str) -> str:
    """A filing link sent to the bot: read it and answer with a short summary."""
    from . import ai
    jid = ai.start(url, "Summarise this filing for an equity analyst in five short bullets: what it is, the key numbers, "
                        "who is affected, what changes, and why it matters. Cite pages.")
    t0 = time.time()
    while ai.JOBS[jid]["state"] == "running" and time.time() - t0 < 150:
        await asyncio.sleep(0.5)
    j = ai.JOBS[jid]
    if j["state"] != "done":
        return f"Could not read that filing: {notify.h(j.get('error') or 'it took too long')}"
    body = notify.h(j["answer"]).replace("【", "[").replace("】", "]")
    body = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", body)
    return f"<b>FILING SUMMARY</b> | {notify.h(j.get('title') or url.rsplit('/', 1)[-1])}\n{body}\n\n<i>{notify.h(j.get('model', ''))} · {j.get('seconds', '')}s</i>"


async def _copilot(text: str) -> str:
    """ask <company> <question> | prep <company> | changes <company>"""
    from . import copilot
    verb, _, rest = text.strip().partition(" ")
    verb = verb.lower()
    words = rest.split()
    sym, question = None, ""
    for n in (3, 2, 1):                              # the company is the first one to three words
        if len(words) >= n:
            hits = await asyncio.to_thread(omni.securities, " ".join(words[:n]), 1)
            if hits and hits[0]["score"] <= 5:
                sym, question = hits[0]["symbol"], " ".join(words[n:])
                break
    if not sym:
        return "Write it as: ask sbi what is the NIM guidance  ·  prep inox india  ·  changes infy"
    kind = {"ask": "CHAT", "prep": "PREP", "changes": "DIFF"}[verb]
    if kind == "CHAT" and not question:
        return f"What would you like to know about {notify.h(sym)}? For example: ask {sym.lower()} what did management guide for margins"
    jid = copilot.start(kind, sym, question)
    t0 = time.time()
    while copilot.ai.JOBS[jid]["state"] == "running" and time.time() - t0 < 150:
        await asyncio.sleep(0.5)
    j = copilot.ai.JOBS[jid]
    if j["state"] != "done":
        return f"That did not finish: {notify.h(j.get('error') or 'it took too long')}"
    head = {"CHAT": f"<b>{notify.h(sym)} | {notify.h(question[:80])}</b>", "PREP": f"<b>{notify.h(sym)} | questions for the next concall</b>",
            "DIFF": f"<b>{notify.h(sym)} | what changed between the last two concalls</b>"}[kind]
    import re as _re
    body = notify.h(j["answer"]).replace("【", "[").replace("】", "]")
    body = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", body)                 # **bold** -> Telegram bold
    body = _re.sub(r"^#+\s*(.+)$", r"<b>\1</b>", body, flags=_re.M)       # headings
    return f"{head}\n{body}\n\n<i>{notify.h(j.get('model', ''))} · {j.get('seconds', '')}s · from the terminal's own data</i>"


async def answer(text: str) -> str:
    t = text.strip()
    low = t.lower().lstrip("/")
    if low in ("start", "help", "?", "hi", "hello"):
        return HELP
    if low in ("status", "health", "ping"):
        return await watchdog.report()
    if low.startswith(("ask ", "prep ", "changes ")):
        return await _copilot(t)
    link = re.search(r"https?://\S+", t)
    if link and re.search(r"\.pdf\b|nsearchives|bseindia\.com/xml-data|sebi\.gov\.in", link.group(0), re.I):
        return await _summarise_link(link.group(0).rstrip(").,>"))
    if low in ("results today", "results", "todays results", "today's results", "summaries"):
        items = [i for i in rsum.feed(24, 80)["items"] if (i.get("data") or i.get("xbrl")) and i.get("verdict")]
        if not items:
            return "No results with figures in the last 24 hours."
        order = sorted(items, key=lambda i: -((i.get("verdict") or {}).get("score") or 0))
        lines = ["<b>Results, last 24 hours</b> (strongest first)"]
        for i in order[:18]:
            f, v = i.get("xbrl") or i["data"], i.get("verdict") or {}
            px = i.get("px") or {}
            lines.append(f"{notify.h(v.get('label', '-')):12} {notify.h(i['symbol'] or i['company'][:18])}: rev {notify.pct(f.get('revenue_yoy'))}, PAT {notify.pct(f.get('pat_yoy'))} YoY"
                         + (f", stock {notify.pct(px['since'])} since" if px.get("traded") and px.get("since") is not None else ""))
        return "\n".join(lines)
    if low.startswith(("chart ", "graph ")):
        from . import chart, universe
        parts = t.split()[1:]
        rng = next((p.upper() for p in parts if p.upper() in ("3M", "6M", "1Y", "2Y", "3Y", "5Y", "YTD")), "1Y")
        q = " ".join(p for p in parts if p.upper() != rng)
        hits = universe.search(q, 1)
        sym = hits[0]["symbol"] if hits else q.upper()
        try:
            png, cap = await chart.png(sym, rng)
        except Exception:
            return f"No price history found for {notify.h(q)}."
        return {"photo": png, "caption": cap}
    if low in ("today", "results today", "results"):
        from . import resday
        txt = await asyncio.to_thread(resday.text, False)
        return txt or "No results board meetings found for today."
    if low in ("gurus", "guru", "super investors", "superinvestors") or low.startswith(("guru ", "gurus ")):
        from . import guru
        if " " in low:
            name = t.split(" ", 1)[1].strip()
            rows = await asyncio.to_thread(guru.of, name)
            if not rows:
                return f"No holdings on file for {notify.h(name)}. Send “gurus” for the list."
            lines = [f"<b>{notify.h(name.title())}: 1%+ holdings</b> (latest shareholding filings)"]
            for r in rows[:30]:
                if r["pct"]:
                    tag = {"NEW": " NEW", "UP": " up", "DOWN": " down"}.get(r["change"] or "", "")
                    lines.append(f"{notify.h(r['symbol'])} {r['pct']:.2f}%{tag}" + (f" (was {r['prev_pct']:.2f}%)" if r["change"] in ("UP", "DOWN") else ""))
            return "\n".join(lines)
        d = await asyncio.to_thread(guru.summary)
        lines = ["<b>Super-investors this quarter</b>"]
        for b in d["board"][:15]:
            moves = "; ".join(x for x in (("new " + ", ".join(b["new"][:4])) if b["new"] else "", ("added " + ", ".join(b["up"][:3])) if b["up"] else "",
                                          ("cut " + ", ".join(b["down"][:3])) if b["down"] else "", ("exited " + ", ".join(b["exit"][:3])) if b["exit"] else "") if x)
            lines.append(f"<b>{notify.h(b['guru'])}</b> ({b['companies']} cos){': ' + notify.h(moves) if moves else ''}")
        if d["mine"]:
            lines.append("\nIn your names: " + "; ".join(f"{m['symbol']} ({', '.join(m['gurus'])})" for m in d["mine"]))
        return "\n".join(lines)
    if low in ("volume", "vol", "unusual volume"):
        from . import volx
        d = await asyncio.to_thread(volx.spikes, 3.0, 15)
        if not d["items"]:
            return "No unusual volume right now."
        return "<b>Unusual volume now</b>\n" + "\n".join(f"<b>{notify.h(x['symbol'])}</b> {x['vol_x']:.1f}x, {(x['chg'] or 0):+.1f}%: {notify.h(x['why'][:110])}" for x in d["items"])
    if low in ("week", "weekly", "weekly digest"):
        from . import weekly
        return await asyncio.to_thread(weekly.text)
    if low in ("why", "movers", "why movers") or low.startswith("why "):
        from . import why
        if low.startswith("why ") and low[4:].strip():
            from . import universe
            hits = universe.search(t[4:].strip(), 1)
            sym = hits[0]["symbol"] if hits else t[4:].strip().upper()
            w = await asyncio.to_thread(why.reasons, sym, 3, 4)
            lines = [f"<b>Why is {notify.h(sym)} moving?</b>"]
            lines += [f"- Filing {notify.h(f['published'][5:16])}: {notify.h(f['text'][:180])}" for f in w["filings"]]
            lines += [f"- News: {notify.h(n['text'][:180])}" for n in w["news"]]
            return "\n".join(lines) if len(lines) > 1 else f"No filing or news on {notify.h(sym)} in the last three days."
        d = await asyncio.to_thread(why.movers, 12, 4.0, False)
        lines = ["<b>Big movers today and the likely reason</b>"]
        for r in d["items"]:
            why_txt = (r["filings"][0]["text"] if r["filings"] else r["news"][0]["text"] if r["news"] else "no filing or news")[:120]
            lines.append(f"<b>{notify.h(r['symbol'])}</b> {r['chg']:+.1f}%: {notify.h(why_txt)}")
        return "\n".join(lines)
    if low in ("ideas", "idea", "top ideas"):
        from . import ideas
        d = await asyncio.to_thread(ideas.ranked)
        lines = ["<b>Top ideas from the terminal's signals</b> (a starting list for research)"]
        for r in d["top"][:12]:
            lines.append(f"+{r['score']} <b>{notify.h(r['symbol'])}</b>: {notify.h('; '.join(r['plus'][:2]))}" + (f" | minus: {notify.h(r['minus'][0])}" if r["minus"] else ""))
        return "\n".join(lines)
    if low in ("brief", "morning brief"):
        return await asyncio.to_thread(research.brief_text)
    if low in ("watchlist", "my names", "w"):
        syms = [r[0] for r in nse.db.execute("SELECT symbol FROM watchlist ORDER BY pos").fetchall()]
        lines = ["<b>Watchlist</b>"]
        for s in syms[:40]:
            q = omni._px().get(s) or await _price(s) or {}
            lines.append(f"{s:12} {notify.inr(q.get('last'), 2):>10} {notify.pct(q.get('chg')):>8}")
        return "<pre>" + notify.h("\n".join(lines[1:])) + "</pre>" if len(lines) > 1 else "Your watchlist is empty."

    r = await asyncio.to_thread(omni.resolve, t)
    if not r:
        return f"I could not match “{notify.h(t)}” to a company or a command. Send “help” for examples."
    cmd = r["cmd"]
    tk = cmd.split()
    head, rest = tk[0], tk[1:]
    if head == "ALRT" and len(tk) == 4:
        personal.add_alert(tk[1], tk[2], float(tk[3]))
        q = await _price(tk[1])
        return f"Alert set: {notify.h(tk[1])} {'above' if tk[2] == '>' else 'below'} {notify.h(tk[3])}. {_px_line(q)}"
    if head == "W" and rest[:1] == ["ADD"] and len(rest) == 2:
        syms = [x[0] for x in nse.db.execute("SELECT symbol FROM watchlist ORDER BY pos").fetchall()]
        if rest[1] in syms:
            return f"{notify.h(rest[1])} is already on your watchlist."
        nse.db.execute("INSERT INTO watchlist VALUES (?, ?)", (rest[1], len(syms)))
        nse.db.commit()
        return f"Added {notify.h(rest[1])} ({notify.h(_name(rest[1]))}) to your watchlist. Its filings and results now reach you first."
    if head == "FS":
        d = await asyncio.to_thread(filings.search, " ".join(rest), 8)
        if not d["items"]:
            return f"No filing since 2020 mentions “{notify.h(' '.join(rest))}”."
        return "\n".join([f"<b>Filings mentioning “{notify.h(' '.join(rest))}”</b> ({d.get('total', len(d['items']))} found)"] + _filing_lines(d["items"], 8, True))
    if head == "N":
        d = await asyncio.to_thread(news.query, "ALL", " ".join(rest), None, 8)
        if not d["items"]:
            return f"No headline on the wire mentions “{notify.h(' '.join(rest))}”."
        return "\n".join([f"<b>News: {notify.h(' '.join(rest))}</b>"] + [f'- <a href="{notify.h(n["link"])}">{notify.h(n["title"][:140])}</a> ({notify.h(n["source"])})' for n in d["items"][:8]])
    if len(tk) >= 3 and tk[1] == "REL":
        lines = ["<b>" + notify.h(" vs ".join([head] + [x for x in rest[1:] if not re.fullmatch(r"\d+[DWMY]|YTD|MAX", x)])) + "</b>"]
        for s in [head] + [x for x in rest[1:] if not re.fullmatch(r"\d+[DWMY]|YTD|MAX", x)]:
            q = omni._px().get(s) or await _price(s) or {}
            ls = _last_summary(s)
            d = (ls or {}).get("data") or {}
            lines.append(f"{notify.h(s)}: {notify.inr(q.get('last'), 2)} ({notify.pct(q.get('chg'))} day)"
                         + (f"; 1y {notify.pct(q.get('r1y'))}" if q.get("r1y") is not None else "")
                         + (f"; last results rev {notify.pct(d.get('revenue_yoy'))}, PAT {notify.pct(d.get('pat_yoy'))} YoY" if d.get("revenue_yoy") is not None else ""))
        return "\n".join(lines)
    sec = (r.get("sec") or {}).get("symbol")
    if sec and (len(tk) == 1 or tk[1] in ("DES", "GP", "MENU")):
        return await _company_card(sec)
    if sec and tk[1] == "RQ":
        try:
            await asyncio.wait_for(results.ensure_history(sec), 20)
        except Exception:
            pass
        official = notify.result_text(sec)
        if official:
            return official + "\nFrom the figures filed with NSE."
        s = _last_summary(sec)
        if s:
            return notify.summary_text(sec, s["company"], s["source"], s["link"], s["published"], s["data"]) or "No figures on file."
        return f"No results on file for {notify.h(sec)} yet."
    if sec and tk[1] == "CN":
        f = filings.query([sec], None, 8)["items"]
        return "\n".join([f"<b>{notify.h(sec)} | latest filings</b>"] + _filing_lines(f, 8)) if f else f"No filings stored for {notify.h(sec)}."
    if sec:
        return (await _company_card(sec)) + f"\n\n“{notify.h(t)}” opens a screen in the terminal: type {notify.h(cmd)} there."
    return f"“{notify.h(t)}” opens a screen in the terminal: type <b>{notify.h(cmd)}</b> there. Send “help” for what I can answer here."


async def run_forever() -> None:
    await asyncio.sleep(20)
    offset = None
    async with httpx.AsyncClient(timeout=40) as c:
        while True:
            cfg = notify.settings()
            if not (cfg.get("token") and cfg.get("chat_id")):
                await asyncio.sleep(10)
                continue
            base = f"https://api.telegram.org/bot{cfg['token']}"
            try:
                if offset is None:                  # do not replay messages sent before this start
                    r = await c.get(f"{base}/getUpdates", params={"offset": -1, "timeout": 0})
                    last = r.json().get("result", [])
                    offset = (last[-1]["update_id"] + 1) if last else 0
                    continue
                r = await c.get(f"{base}/getUpdates", params={"offset": offset, "timeout": 25, "allowed_updates": '["message"]'})
                for u in r.json().get("result", []):
                    offset = u["update_id"] + 1
                    msg = u.get("message") or {}
                    if (msg.get("chat") or {}).get("id") != cfg["chat_id"] or not msg.get("text"):
                        continue                    # only the paired chat is answered
                    try:
                        reply = await asyncio.wait_for(answer(msg["text"][:300]), 60)
                    except Exception as exc:
                        reply = f"That did not work ({type(exc).__name__}). Send “help” for examples."
                    if isinstance(reply, dict) and reply.get("photo"):
                        if not await notify.send_photo(reply["photo"], reply.get("caption", "")):
                            notify.send("Could not send the chart.", html=True)
                    else:
                        notify.send(reply, html=True)
            except Exception:
                await asyncio.sleep(5)
