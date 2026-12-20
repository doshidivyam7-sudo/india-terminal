"""Ask the terminal from your phone, on GitHub. At the start of each run the job reads what you sent the bot since the last
run (Telegram getUpdates) and answers, so a reply comes at the next run (15 minutes in market hours, 30 otherwise), not
instantly as on the laptop. Words are read by the laptop's own command parser (omni.resolve): "sbi results", "kwality
pharma", "infy vs tcs", "alert lt above 4000", "add piccadily", "buyback". Only your chat (TELEGRAM_CHAT_ID) is answered.

AI answers (ask / prep / changes / a pasted filing link) use Groq when the GROQ_API_KEY secret is set."""
import os
import re
import time
from datetime import timedelta

import core
from core import now_ist

NSE_API = "https://www.nseindia.com/api/corporate-announcements"
GROQ = "https://api.groq.com/openai/v1"
GROQ_PREFER = ["openai/gpt-oss-120b", "llama-3.3-70b-versatile", "moonshotai/kimi-k2-instruct", "openai/gpt-oss-20b", "llama-3.1-8b-instant"]

HELP = """<b>Ask the terminal</b> (answered from GitHub at the next run: every 5 minutes in market hours, 15 on weekday evenings, 30 at night and weekends)
Send plain words. Examples:
- sbi results
- kwality pharma (price, last quarters, latest filings)
- hdfc bank filings
- infy vs tcs
- alert lt above 4000
- add piccadily · remove piccadily
- watchlist
- buyback (searches the last two days of filings)
- why (big movers and the likely reason), why tata steel
- today (results board meetings today), volume (unusual volume now)
- brief · wrap · week
- status
- ask sbi what is the NIM guidance
- prep inox india (questions for the next concall)
- changes infy (what changed between the last two concalls)
- or paste any filing PDF link for a summary
- terminal (opens your full terminal for 3 hours: a link and password come here), terminal 5h, stop terminal
Not on GitHub: charts, gurus, ideas, news search (they need the laptop terminal)."""


def _fmt():
    from backend import notify
    return notify.h, notify.inr, notify.pct


# ---- data ---------------------------------------------------------------------------------------------------------------------
def filings(c, sym: str, n: int = 8) -> list[dict]:
    r = c.get(NSE_API, params={"index": "equities", "symbol": sym})
    r.raise_for_status()
    rows = r.json() if isinstance(r.json(), list) else []
    return [{"published": (x.get("sort_date") or "").strip(), "desc": (x.get("desc") or "").strip(),
             "text": " ".join((x.get("attchmntText") or "").split()), "link": x.get("attchmntFile") or ""} for x in rows[:n]]


def _filing_lines(items: list[dict], with_name: bool = False) -> list[str]:
    h, _, _ = _fmt()
    out = []
    for f in items:
        text = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", f["text"], flags=re.I) or f["desc"]
        who = f"<b>{h(f['sym'])}</b> " if with_name and f.get("sym") else ""
        link = f' <a href="{h(f["link"])}">pdf</a>' if f.get("link") else ""
        out.append(f"- {h(f['published'][:16])} {who}{h(f['desc'][:60])}: {h(text[:160])}{link}")
    return out


def quarters(sym: str) -> list[dict]:
    """The last five quarters from Yahoo, newest first, Rs crore."""
    import yfinance as yf
    q = yf.Ticker(sym + ".NS").quarterly_income_stmt
    if q is None or q.empty:
        return []

    def row(*names):
        for nm in names:
            if nm in q.index:
                return [float(v) / 1e7 if v == v else None for v in q.loc[nm].tolist()]
        return [None] * len(q.columns)
    rev, pat, ebitda = row("Total Revenue", "Operating Revenue"), row("Net Income", "Net Income Common Stockholders"), row("EBITDA", "Normalized EBITDA")
    return [{"qe": col.strftime("%b %Y"), "revenue": rev[i], "pat": pat[i], "ebitda": ebitda[i]} for i, col in enumerate(q.columns)]


def _yoy(a, b):
    return (a / b - 1) * 100 if a is not None and b else None


def results_text(sym: str) -> str | None:
    h, inr, pct = _fmt()
    qs = quarters(sym)
    if not qs or qs[0]["revenue"] is None:
        return None
    lines = [f"{'':9}{'Revenue':>10}{'PAT':>9}{'EBITDA%':>9}"]
    for x in qs:
        m = x["ebitda"] / x["revenue"] * 100 if x["ebitda"] is not None and x["revenue"] else None
        lines.append(f"{x['qe']:9}{inr(x['revenue'], 0):>10}{inr(x['pat'], 0):>9}{(f'{m:.1f}' if m is not None else '-'):>9}")
    head = f"<b>{h(sym)} | results</b> (Rs crore, Yahoo's quarterly figures)"
    yoy = ""
    if len(qs) >= 5:
        yoy = f"\nLatest quarter ({qs[0]['qe']}): revenue {pct(_yoy(qs[0]['revenue'], qs[4]['revenue']))}, PAT {pct(_yoy(qs[0]['pat'], qs[4]['pat']))} YoY"
    return f"{head}\n<pre>{h(chr(10).join(lines))}</pre>{yoy}"


def card(c, sym: str) -> str:
    import digests
    from backend import universe
    h, inr, pct = _fmt()
    name = dict((m[0], m[1]) for m in universe.master).get(sym)
    px = digests.history([sym]).get(sym)
    out = [f"<b>{h(sym)}</b>" + (f" | {h(name)}" if name else "")]
    if px:
        out.append(f"Rs {inr(px['last'], 2)} ({pct(px['chg'])} day, {pct(px['r1w'])} week, {pct(px['r1m'])} month; {pct(px['from_hi'])} from 52-week high)")
    try:
        qs = quarters(sym)
        if len(qs) >= 5 and qs[0]["revenue"]:
            out.append(f"Last results ({qs[0]['qe']}): revenue Rs {inr(qs[0]['revenue'], 0)} cr {pct(_yoy(qs[0]['revenue'], qs[4]['revenue']))} YoY, "
                       f"PAT Rs {inr(qs[0]['pat'], 0)} cr {pct(_yoy(qs[0]['pat'], qs[4]['pat']))} YoY")
    except Exception:
        pass
    try:
        f = filings(c, sym, 5)
        if f:
            out.append("<b>Latest filings</b>\n" + "\n".join(_filing_lines(f)))
    except Exception:
        pass
    return "\n".join(out)


def _day_lists(c, days: int = 2) -> list[dict]:
    """The last few days' filings across the market (main board and SME), today first."""
    rows, now = [], now_ist()
    for idx in ("equities", "sme"):
        for d in (now - timedelta(days=i) for i in range(days)):
            day = d.strftime("%d-%m-%Y")
            r = c.get(NSE_API, params={"index": idx, "from_date": day, "to_date": day})
            if r.status_code == 200 and isinstance(r.json(), list):
                rows += r.json()
            time.sleep(0.5)
    return [{"sym": (x.get("symbol") or "").strip(), "published": (x.get("sort_date") or "").strip(), "desc": (x.get("desc") or "").strip(),
             "text": " ".join((x.get("attchmntText") or "").split()), "link": x.get("attchmntFile") or ""} for x in rows]


def _nifty500_moves() -> list[dict]:
    """Today's move and volume multiple for every Nifty 500 name (one Yahoo download, about half a minute)."""
    import market
    from backend import universe
    px = market.prices(universe.members)
    part = market._market_open_part()
    out = []
    for s, q in px.items():
        if q.get("avg_vol"):
            out.append({"symbol": s, **q, "vol_x": q["vol"] / q["avg_vol"] / part, "turnover": q["vol"] * q["last"] / 1e7})
    return out


# ---- AI through Groq -------------------------------------------------------------------------------------------------------------
_model = {}


def _groq(c, prompt: str, system: str, max_tokens: int = 900) -> str:
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError("no GROQ_API_KEY")
    hdr = {"Authorization": f"Bearer {key}"}
    if "id" not in _model:
        ids = [m["id"] for m in c.get(f"{GROQ}/models", headers=hdr).json().get("data", [])]
        _model["id"] = next((m for m in GROQ_PREFER if m in ids), ids[0] if ids else "llama-3.3-70b-versatile")
    t0 = time.time()
    r = c.post(f"{GROQ}/chat/completions", headers=hdr, timeout=120, json={
        "model": _model["id"], "max_tokens": max_tokens, "temperature": 0.2,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    r.raise_for_status()
    _model["seconds"] = round(time.time() - t0, 1)
    return r.json()["choices"][0]["message"]["content"].strip()


def _ai_html(text: str) -> str:
    h, _, _ = _fmt()
    body = h(text).replace("【", "[").replace("】", "]")
    body = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", body)
    return re.sub(r"^#+\s*(.+)$", r"<b>\1</b>", body, flags=re.M)


def _ai_note() -> str:
    return f"\n\n<i>Groq {_model.get('id', '')} · {_model.get('seconds', '')}s · from NSE filings</i>"


NO_AI = "AI answers need the GROQ_API_KEY secret on GitHub (free at console.groq.com). Everything else works without it."


def summarise_link(c, url: str) -> str:
    import alerts
    if not os.environ.get("GROQ_API_KEY"):
        return NO_AI
    text = alerts.pdf_text(c, url)[:14000]
    if not text.strip():
        return "Could not read that filing (no text in the PDF)."
    ans = _groq(c, f"Filing text:\n{text}", "Summarise this filing for an equity analyst in five short bullets: what it is, the key numbers, "
                "who is affected, what changes, and why it matters.")
    return f"<b>FILING SUMMARY</b> | {_fmt()[0](url.rsplit('/', 1)[-1])}\n{_ai_html(ans)}{_ai_note()}"


def copilot(c, text: str) -> str:
    """ask <company> <question> | prep <company> | changes <company>, read against the company's own filings."""
    import alerts
    from backend import omni
    h, _, _ = _fmt()
    verb, _, rest = text.strip().partition(" ")
    verb, words = verb.lower(), rest.split()
    sym, question = None, ""
    for n in (3, 2, 1):
        if len(words) >= n:
            hits = omni.securities(" ".join(words[:n]), 1)
            if hits and hits[0]["score"] <= 5:
                sym, question = hits[0]["symbol"], " ".join(words[n:])
                break
    if not sym:
        return "Write it as: ask sbi what is the NIM guidance  ·  prep inox india  ·  changes infy"
    if verb == "ask" and not question:
        return f"What would you like to know about {h(sym)}? For example: ask {sym.lower()} what did management guide for margins"
    if not os.environ.get("GROQ_API_KEY"):
        return NO_AI
    fs = filings(c, sym, 300)
    calls = [f for f in fs if re.search(r"transcript", f["desc"] + " " + f["text"], re.I) and f["link"]]
    if verb == "changes":
        if len(calls) < 2:
            return f"Fewer than two concall transcripts on NSE for {h(sym)}."
        a, b = (alerts.pdf_text(c, calls[i]["link"])[:7000] for i in (0, 1))
        prompt = f"LATEST CALL ({calls[0]['published'][:10]}):\n{a}\n\nPREVIOUS CALL ({calls[1]['published'][:10]}):\n{b}"
        system = "Compare these two earnings calls of the same company. List what changed: guidance, tone, new risks, numbers, plans. Short bullets."
        head = f"<b>{h(sym)} | what changed between the last two concalls</b>"
    else:
        docs = calls[:1] + [f for f in fs if re.search(r"investor presentation|financial result", f["desc"] + " " + f["text"], re.I) and f["link"]][:1]
        ctx = "\n\n".join(f"[{d['desc']} {d['published'][:10]}]\n{alerts.pdf_text(c, d['link'])[:6500]}" for d in docs)
        recent = "\n".join(f"- {f['published'][:10]} {f['desc']}: {f['text'][:200]}" for f in fs[:15])
        prompt = f"Recent filings:\n{recent}\n\nDocuments:\n{ctx}"
        if verb == "prep":
            system = "From this company's latest filings, write 12 sharp questions for its next earnings call, each with one line on why it matters."
            head = f"<b>{h(sym)} | questions for the next concall</b>"
        else:
            prompt += f"\n\nQuestion: {question}"
            system = "Answer the question using only these filings. Quote numbers and say which document they come from. If they do not say, say so."
            head = f"<b>{h(sym)} | {h(question[:80])}</b>"
    return f"{head}\n{_ai_html(_groq(c, prompt, system))}{_ai_note()}"


# ---- the full terminal (.github/workflows/terminal.yml) ---------------------------------------------------------------------
def _gh(c, method: str, path: str, **kw):
    repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (repo and tok):
        raise RuntimeError("no GitHub token in this run")
    return c.request(method, f"https://api.github.com/repos/{repo}/{path}", timeout=30,
                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}, **kw)


def start_terminal(c, hours: str) -> str:
    r = _gh(c, "POST", "actions/workflows/terminal.yml/dispatches", json={"ref": "main", "inputs": {"hours": hours}})
    if r.status_code != 204:
        return f"Could not start the terminal (GitHub answered {r.status_code})."
    return f"Starting your India Terminal for {hours} hours. The link and password arrive here in about two minutes."


def stop_terminal(c) -> str:
    runs = _gh(c, "GET", "actions/workflows/terminal.yml/runs", params={"status": "in_progress"}).json().get("workflow_runs", [])
    for run in runs:
        _gh(c, "POST", f"actions/runs/{run['id']}/cancel")
    return "Stopping the terminal. Your changes are saved as it closes." if runs else "The terminal is not running."


# ---- the answer ----------------------------------------------------------------------------------------------------------------
def answer(c, text: str, st: dict, private: dict) -> str:
    import digests
    from backend import omni, universe
    h, inr, pct = _fmt()
    watch = core.watch_set(private)                  # read fresh: an add or remove earlier in this run counts
    t = text.strip()
    low = t.lower().lstrip("/")
    if low in ("start", "help", "?", "hi", "hello"):
        return HELP
    if low in ("status", "health", "ping"):
        day = [e for e in st.get("log", []) if e["day"] == core.today()]
        return (f"<b>Status</b> (GitHub)\nLast check: {h(st.get('last_check', 'not yet'))}\nYour names: {len(watch)}; "
                f"price alerts watching: {sum(1 for a in private.get('alerts', []) if not a.get('hit_ts'))}\n"
                f"Logged today: {len(day)} event(s)\nAI: {'Groq on' if os.environ.get('GROQ_API_KEY') else 'off (no GROQ_API_KEY)'}")
    if low in ("terminal", "open terminal", "start terminal", "terminal on") or re.fullmatch(r"terminal \d(\.\d)?h?", low):
        return start_terminal(c, (re.findall(r"\d(?:\.\d)?", low) or ["3"])[0])
    if low in ("stop terminal", "terminal off", "close terminal"):
        return stop_terminal(c)
    if low.startswith(("ask ", "prep ", "changes ")):
        return copilot(c, t)
    link = re.search(r"https?://\S+", t)
    if link and re.search(r"\.pdf\b|nsearchives|bseindia\.com/xml-data|sebi\.gov\.in", link.group(0), re.I):
        return summarise_link(c, link.group(0).rstrip(").,>"))
    if low in ("today", "results today", "results", "todays results", "today's results"):
        day = now_ist().strftime("%d-%b-%Y")
        cal = [e for e in digests._nse(c, "/api/event-calendar") if e.get("date") == day and "result" in (e.get("purpose") or "").lower()]
        if not cal:
            return "No results board meetings found for today."
        cal.sort(key=lambda e: (e.get("symbol") not in watch, e.get("symbol") or ""))
        return f"<b>Results board meetings today</b> ({len(cal)}; your names first)\n" + ", ".join(
            (f"<b>{h(e['symbol'])}</b>" if e.get("symbol") in watch else h(e.get("symbol"))) for e in cal[:80])
    if low in ("volume", "vol", "unusual volume"):
        rows = sorted((x for x in _nifty500_moves() if x["vol_x"] >= 3 and x["turnover"] >= 2), key=lambda x: -x["vol_x"])[:15]
        if not rows:
            return "No unusual volume in the Nifty 500 right now."
        return "<b>Unusual volume now</b> (Nifty 500)\n" + "\n".join(
            f"<b>{h(x['symbol'])}</b> {x['vol_x']:.1f}x, {x['chg']:+.1f}%, Rs {inr(x['turnover'], 0)} cr traded" for x in rows)
    if low in ("week", "weekly", "weekly digest"):
        return digests.weekly_text(st, watch)
    if low in ("brief", "morning brief"):
        return digests.brief_text(c, st, private, watch)
    if low in ("wrap", "evening wrap"):
        return digests.wrap_text(c, st, watch)
    if low in ("watchlist", "my names", "w"):
        px = digests.history(watch)
        rows = [f"{s:12} {inr(px[s]['last'], 2):>10} {pct(px[s].get('chg')):>8}" for s in sorted(watch) if s in px]
        return "<pre>" + h("\n".join(rows)) + "</pre>" if rows else "Your watchlist is empty."
    if low in ("why", "movers", "why movers"):
        moves = sorted((x for x in _nifty500_moves() if abs(x["chg"]) >= 4), key=lambda x: -abs(x["chg"]))[:12]
        if not moves:
            return "No Nifty 500 name has moved 4% or more today."
        latest = {}
        for f in sorted(_day_lists(c, 4), key=lambda f: f["published"]):
            latest[f["sym"]] = f
        lines = ["<b>Big movers today and the likely reason</b>"]
        for x in moves:
            f = latest.get(x["symbol"])
            why = (f["desc"] + ": " + f["text"])[:120] if f else "no filing in the last four days"
            lines.append(f"<b>{h(x['symbol'])}</b> {x['chg']:+.1f}%: {h(why)}")
        return "\n".join(lines)
    if low.startswith(("remove ", "drop ", "unwatch ")):
        hits = universe.search(t.split(" ", 1)[1], 1)
        sym = hits[0]["symbol"] if hits else t.split(" ", 1)[1].strip().upper()
        before = len(private.get("watchlist", []))
        private["watchlist"] = [r for r in private.get("watchlist", []) if r.get("symbol") != sym]
        if len(private["watchlist"]) == before:
            return f"{h(sym)} is not on your watchlist."
        private["_changed"] = True
        return f"Removed {h(sym)} from your watchlist."
    if low.startswith("why "):
        hits = universe.search(t[4:].strip(), 1)
        sym = hits[0]["symbol"] if hits else t[4:].strip().upper()
        cutoff = (now_ist() - timedelta(days=3)).strftime("%Y-%m-%d")
        f = [x for x in filings(c, sym, 20) if x["published"] >= cutoff]
        px = digests.history([sym]).get(sym)
        head = f"<b>Why is {h(sym)} moving?</b>" + (f" ({pct(px['chg'])} today)" if px else "")
        return "\n".join([head] + _filing_lines(f[:6])) if f else f"{head}\nNo filing on {h(sym)} in the last three days."

    r = omni.resolve(t)
    if not r:
        return f"I could not match “{h(t)}” to a company or a command. Send “help” for examples."
    cmd = r["cmd"]
    tk = cmd.split()
    head, rest = tk[0], tk[1:]
    if head == "ALRT" and len(tk) == 4:
        alerts_ = private.setdefault("alerts", [])
        alerts_.append({"id": max([a.get("id") or 0 for a in alerts_] + [0]) + 1, "symbol": tk[1], "op": tk[2], "level": float(tk[3]),
                        "created": time.time(), "hit_ts": None, "hit_px": None})
        private["_changed"] = True
        px = digests.history([tk[1]]).get(tk[1])
        return f"Alert set: {h(tk[1])} {'above' if tk[2] == '>' else 'below'} {h(tk[3])}." + (f" Now Rs {inr(px['last'], 2)}." if px else "")
    if head == "W" and rest[:1] == ["ADD"] and len(rest) == 2:
        wl = private.setdefault("watchlist", [])
        if any(x.get("symbol") == rest[1] for x in wl):
            return f"{h(rest[1])} is already on your watchlist."
        wl.append({"symbol": rest[1], "pos": len(wl)})
        private["_changed"] = True
        return f"Added {h(rest[1])} to your watchlist. Its filings now reach you from the next run."
    if head == "FS":
        q = " ".join(rest).lower()
        hits = [f for f in _day_lists(c) if q in (f["desc"] + " " + f["text"]).lower()]
        hits.sort(key=lambda f: f["published"], reverse=True)
        if not hits:
            return f"No filing in the last two days mentions “{h(' '.join(rest))}”. (GitHub keeps no filing archive; the laptop searches back to 2020.)"
        return "\n".join([f"<b>Filings mentioning “{h(' '.join(rest))}”</b> (last two days, {len(hits)} found)"] + _filing_lines(hits[:10], True))
    if head == "N":
        return "News search needs the laptop terminal."
    if len(tk) >= 3 and tk[1] == "REL":
        syms = [head] + [x for x in rest[1:] if not re.fullmatch(r"\d+[DWMY]|YTD|MAX", x)]
        px = digests.history(syms)
        lines = [f"<b>{h(' vs '.join(syms))}</b>"]
        for s in syms:
            q = px.get(s) or {}
            line = f"{h(s)}: {inr(q.get('last'), 2)} ({pct(q.get('chg'))} day, {pct(q.get('r1m'))} month, {pct(q.get('from_hi'))} from high)"
            try:
                qs = quarters(s)
                if len(qs) >= 5:
                    line += f"; last results rev {pct(_yoy(qs[0]['revenue'], qs[4]['revenue']))}, PAT {pct(_yoy(qs[0]['pat'], qs[4]['pat']))} YoY"
            except Exception:
                pass
            lines.append(line)
        return "\n".join(lines)
    sec = (r.get("sec") or {}).get("symbol")
    if sec and len(tk) > 1 and tk[1] == "RQ":
        return results_text(sec) or f"No quarterly figures on Yahoo for {h(sec)}."
    if sec and len(tk) > 1 and tk[1] == "CN":
        f = filings(c, sec, 8)
        return "\n".join([f"<b>{h(sec)} | latest filings</b>"] + _filing_lines(f)) if f else f"No filings on NSE for {h(sec)}."
    if sec:
        extra = "" if len(tk) == 1 or tk[1] in ("DES", "GP", "MENU") else f"\n\n“{h(t)}” opens a screen in the laptop terminal: type {h(cmd)} there."
        return card(c, sec) + extra
    return f"“{h(t)}” opens a screen in the laptop terminal: type <b>{h(cmd)}</b> there. Send “help” for what I can answer here."


def run(c, st: dict, private: dict) -> bool:
    """Answer what you sent since the last run (polling). Returns True when your private data changed. When the bot
    points at the Cloudflare Worker (webhook), Telegram refuses polling and each message arrives through job "phone"."""
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return False
    r = c.get(f"https://api.telegram.org/bot{token}/getUpdates",
              params={"offset": st.get("tg_offset", 0), "timeout": 0, "allowed_updates": '["message"]'})
    if r.status_code == 409:
        return False                                  # webhook mode: messages come through the Cloudflare Worker
    if r.status_code != 200:
        print(f"Telegram getUpdates answered {r.status_code}")
        return False
    msgs = []
    for u in r.json().get("result", []):
        st["tg_offset"] = u["update_id"] + 1
        m = u.get("message") or {}
        if str((m.get("chat") or {}).get("id")) == str(chat) and m.get("text") and time.time() - m.get("date", 0) < 6 * 3600:
            msgs.append(m["text"][:300])
    return reply_all(c, msgs, st, private)


def reply_all(c, msgs: list[str], st: dict, private: dict) -> bool:
    """Answer each message, send the replies at once. Returns True when your private data changed."""
    from backend import notify
    for text in msgs[:10]:
        try:
            reply = answer(c, text, st, private)
        except Exception as exc:
            reply = f"That did not work ({type(exc).__name__}). Send “help” for examples."
        notify.send(reply, html=True)
    if msgs:
        print(f"Phone: answered {min(len(msgs), 10)} message(s)")
        core.flush(c)
    return bool(private.pop("_changed", False))


def webhook(c, url: str) -> int:
    """Point the bot at the Cloudflare Worker (messages then start a GitHub run at once), or "off" to go back to polling."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    base = f"https://api.telegram.org/bot{token}"
    if url.strip().lower() in ("", "off"):
        r = c.post(f"{base}/deleteWebhook")
    else:
        r = c.post(f"{base}/setWebhook", json={"url": url.strip(), "allowed_updates": ["message"], "drop_pending_updates": False})
    print("Telegram:", r.json().get("description") or r.status_code)
    return 0 if r.json().get("ok") else 1
