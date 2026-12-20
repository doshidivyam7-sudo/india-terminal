"""Results summaries: every results filing is read by the local model as soon as it is filed.

The model pulls the quarter, previous quarter and year-ago quarter out of the PDF as JSON; growth
and margins are then computed here (not by the model), and the structured NSE figures replace the
model's numbers as soon as they are filed. Your names jump the queue.
"""
import asyncio
import json
import math
import re
import time

import httpx

from . import ai, concalls, nse, pdftext, react, restable, results

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS result_summary (
        key TEXT PRIMARY KEY, state TEXT, data TEXT, error TEXT, model TEXT, seconds REAL, ts REAL, tries INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS results_seen ON results (seen);
    """
)
nse.db.commit()

status = {"current": None, "done": 0, "last_error": None}
LOOKBACK_H = 36
MODEL_WITHIN_H = 10         # the model reads filings outside your names only while they are this fresh
SEND_WITHIN_H = 3            # a summary goes to the phone only if the filing is this fresh
summary_hooks = []           # callables(symbol, company, source, link, published, data)
highlight_hooks = []         # the same, when highlights are added to figures already sent
QUERY = ("statement of unaudited audited financial results quarter ended revenue from operations total income other income "
         "finance costs depreciation amortisation exceptional items profit before tax net profit for the period earnings per share "
         "consolidated standalone segment")
NOTES_QUERY = ("notes exceptional item one-time auditor qualified opinion emphasis of matter material uncertainty going concern "
               "interim dividend declared per share acquisition subsidiary demerger merger scheme allotment preferential issue "
               "QIP fund raise capacity expansion commissioned order received litigation demand tax impairment write-off labour codes "
               "discontinued operations segment change accounting policy")
ROUTINE = re.compile(r"(approved by the board|reviewed by the audit committee|limited review|unmodified (opinion|conclusion)|"
                     r"regrouped|rearranged|reclassified wherever|in accordance with (ind ?as|the recognition)|regulation 33|"
                     r"are available on the website|single (reportable|business|operating) segment|not annualised|"
                     r"statutory auditors have (carried out|issued)|not an audit|review of (the )?interim|moderate assurance|"
                     r"ind ?as ?34|sre ?2410|intercompany|inter-company|cash flow|typographical|conducted (a|our) review|"
                     r"prepared in accordance|consolidated (financial )?(results|statements) include|standalone and consolidated)", re.I)
DIRECTION = re.compile(r"\b(revenue|income|sales|turnover|profit|pat|pbt|ebitda|margin|eps|earnings)\b.{0,60}"
                       r"\b(increas|decreas|rose|rise|grew|grow|fell|fall|declin|higher|lower|improv|up by|down by|drop|surg|jump)", re.I)


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(t).lower())


def _quoted(quote: str, doc_norm: str) -> bool:
    """Is the quote really in the filing? Any run of six consecutive words must appear (spacing and OCR noise ignored)."""
    words = re.findall(r"[A-Za-z0-9.,%/()-]+", str(quote))
    if len(_norm(quote)) < 20:
        return False
    if len(words) <= 6:
        return _norm(quote) in doc_norm
    return any(len(_norm("".join(words[i:i + 6]))) >= 18 and _norm("".join(words[i:i + 6])) in doc_norm for i in range(len(words) - 5))


def highlights(raw, text: str) -> list[dict]:
    """Keep only points that quote the filing, are not boilerplate and do not restate the growth numbers."""
    doc = _norm(text)
    out, seen = [], set()
    for hl in raw or []:
        if isinstance(hl, str):
            hl = {"point": hl, "quote": ""}
        if not isinstance(hl, dict):
            continue
        point, quote = str(hl.get("point") or "").strip(), str(hl.get("quote") or "").strip()
        if len(point) < 15 or ROUTINE.search(point) or DIRECTION.search(point) or not _quoted(quote, doc):
            continue
        key = _norm(point)[:40]
        if key in seen:
            continue
        seen.add(key)
        out.append({"point": point[:300], "quote": quote[:300]})
    return out[:4]


PROMPT = """Below are passages from an Indian company's quarterly financial results filing.
Return ONLY a JSON object with these keys:
"period": the latest quarter, e.g. "Q2 FY27 (quarter ended 30-Sep-2026)",
"basis": "Consolidated" or "Standalone" (use consolidated figures if both are given),
"unit": the unit the table is printed in, e.g. "Rs lakh", "Rs crore", "Rs million", "Rs thousand", "Rs",
"revenue", "other_income", "finance_costs", "depreciation", "exceptional", "pbt", "pat", "eps":
    each a list of three numbers [latest quarter, previous quarter, same quarter last year], copied exactly from the
    quarterly columns of the table (not the half-year or full-year columns). Use null for any you cannot find.
    "exceptional" is the exceptional items line (negative if it is a loss); "pbt" is profit before tax; "pat" is net profit for the period.
Never invent numbers. No emojis."""

UNIT = [(r"lakh|lac", 0.01), (r"crore|cr\b", 1.0), (r"million|mn\b", 0.1), (r"billion|bn\b", 100.0), (r"thousand|'000|000s", 1e-4)]


def _scale(unit: str) -> float:
    u = (unit or "").lower()
    for pat, f in UNIT:
        if re.search(pat, u):
            return f
    return 1e-7 if re.search(r"\brs\.?\b|rupees|inr|₹", u) else 1.0


MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def _period(text) -> str | None:
    """Work the fiscal quarter out from the quarter-end date rather than trusting the model's label."""
    t = str(text or "").lower()
    m = re.search(r"(\d{1,2})[\s./-]*(?:st|nd|rd|th)?[\s./-]*([a-z]{3})[a-z]*[\s.,/-]*(\d{4})", t) or None
    if m and m.group(2) in MONTHS:
        mon, yr = MONTHS[m.group(2)], int(m.group(3))
    elif (m2 := re.search(r"\b([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", t)) and m2.group(1) in MONTHS:
        mon, yr = MONTHS[m2.group(1)], int(m2.group(3))
    else:
        m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", t)
        if not m:
            return text
        mon, yr = int(m.group(2)), int(m.group(3))
    q = {6: 1, 9: 2, 12: 3, 3: 4}.get(mon)
    fy = yr + 1 if mon > 3 else yr
    return f"Q{q} FY{fy % 100:02d} (quarter to {('Jun', 'Sep', 'Dec', 'Mar')[q - 1]} {yr})" if q else text


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.replace(",", "").strip()
        neg = s.startswith("(") and s.endswith(")")
        try:
            x = float(s.strip("()"))
            return -x if neg else x
        except ValueError:
            return None
    return None


def _repair(values: list) -> list:
    """Scanned PDFs often lose the decimal point (1,236.50 read as 123650). When a whole number sits 30x or
    more away from the same line's decimal figures, scale it by the power of ten that brings it in line."""
    nums = [_num(v) for v in values]
    dec = [abs(n) for v, n in zip(values, nums) if n and ((isinstance(v, float) and not float(v).is_integer()) or (isinstance(v, str) and "." in v))]
    if not dec:
        return nums
    ref = sorted(dec)[len(dec) // 2]
    out = []
    for v, n in zip(values, nums):
        whole = isinstance(v, int) or (isinstance(v, float) and float(v).is_integer()) or (isinstance(v, str) and "." not in v)
        if n and whole and abs(n) / ref > 30:
            k = min((10, 100, 1000), key=lambda k: abs(math.log(abs(n) / k / ref)))
            if 1 / 3 <= abs(n) / k / ref <= 3:
                n = n / k
        out.append(n)
    return out


def _growth(cur, old):
    if cur is None or old is None or old == 0:
        return None
    g = (cur - old) / abs(old) * 100
    # a scanned PDF misread by the model shows up as a wild jump; better blank than wrong
    if abs(g) > 400 and (abs(cur) > 20 * abs(old) or abs(old) > 20 * abs(cur)):
        return None
    return g


def compute(raw: dict) -> dict:
    """Model JSON -> crore figures with YoY/QoQ and margins worked out here."""
    f = _scale(raw.get("unit"))
    col = {}
    for k in ("revenue", "other_income", "finance_costs", "depreciation", "exceptional", "pbt", "pat", "eps"):
        v = raw.get(k)
        v = (list(v) + [None] * 3)[:3] if isinstance(v, list) else [None] * 3
        col[k] = [(x * (1 if k == "eps" else f)) if x is not None else None for x in _repair(v)]

    def ebitda(i):
        p, d, fc = col["pbt"][i], col["depreciation"][i], col["finance_costs"][i]
        if None in (p, d, fc):
            return None
        return p - (col["exceptional"][i] or 0) + fc + d - (col["other_income"][i] or 0)

    col["ebitda"] = [ebitda(i) for i in range(3)]
    months = 6 if raw.get("months") == 6 else 3
    period = _period(raw.get("period"))
    if months == 6 and period:
        m = re.match(r"Q(\d) FY(\d\d) \(quarter to (.*)\)", str(period))
        if m:
            period = f"H{1 if m.group(1) == '2' else 2} FY{m.group(2)} (half-year to {m.group(3)})"
    out = {"period": period, "basis": raw.get("basis"), "unit": raw.get("unit"), "source": raw.get("source") or "pdf", "months": months}
    for k in ("revenue", "ebitda", "pat", "eps"):
        c, q, y = col[k]
        out[k], out[k + "_qoq"], out[k + "_yoy"] = c, _growth(c, q), _growth(c, y)
    for k, base in (("ebitda_m", "ebitda"), ("pat_m", "pat")):
        r = col["revenue"]
        m = [(col[base][i] / r[i] * 100) if col[base][i] is not None and r[i] else None for i in range(3)]
        out[k] = m[0]
        out[k + "_qoq_bps"] = (m[0] - m[1]) * 100 if None not in (m[0], m[1]) else None
        out[k + "_yoy_bps"] = (m[0] - m[2]) * 100 if None not in (m[0], m[2]) else None
    out["exceptional"] = col["exceptional"][0]
    checks = []
    rev, pat = col["revenue"][0], col["pat"][0]
    if out["ebitda_m"] is not None and not -150 <= out["ebitda_m"] <= 100:
        out["ebitda_m"] = out["ebitda_m_qoq_bps"] = out["ebitda_m_yoy_bps"] = None
        checks.append("EBITDA did not reconcile with revenue")
    eb, oi = col["ebitda"][0], col["other_income"][0] or 0
    if eb is not None and pat is not None and pat > 0 and eb + oi < pat * 0.9:
        # operating profit cannot be smaller than net profit unless a line was misread
        for k in ("ebitda", "ebitda_qoq", "ebitda_yoy", "ebitda_m", "ebitda_m_qoq_bps", "ebitda_m_yoy_bps"):
            out[k] = None
        checks.append("EBITDA could not be worked out reliably")
    if rev and pat is not None and abs(pat) > 3 * abs(rev) + 1:
        checks.append("profit is several times revenue: the units may have been misread")
    for k in ("revenue", "pat"):
        c, q, y = col[k]
        if c is not None and ((q and out[k + "_qoq"] is None) or (y and out[k + "_yoy"] is None)):
            checks.append(f"{k.replace('pat', 'profit')} columns disagree by more than 20x")
            if q and y and out[k + "_qoq"] is None and out[k + "_yoy"] is None:
                out[k] = None                      # the latest figure is the odd one out: do not show it
                if k == "revenue":
                    out["ebitda_m"] = out["ebitda_m_qoq_bps"] = out["ebitda_m_yoy_bps"] = out["pat_m"] = None
    out["pat_m"] = out["pat_m"] if out["pat_m"] is None or -500 <= out["pat_m"] <= 500 else None
    out["checks"] = checks
    out["highlights"] = []                       # filled by _summarise, which has the filing text to check quotes against
    return out


HL_SPEC = '"highlights": a list of 2 to 4 objects {"point": ..., "quote": ...}. "point" is one short plain sentence an equity\n    analyst would want from the NOTES and the auditor\'s report: exceptional or one-off items, auditor qualification or\n    emphasis of matter, dividend, fund raising, acquisitions, demergers, new capacity, orders, litigation, segment changes,\n    change of accounting policy. "quote" is the exact words copied from the passages (8 to 25 words) that prove the point.\n    Do NOT say whether revenue, profit, margins or EPS rose or fell: that is calculated separately.\n    Do NOT include routine statements (results approved by the board, limited review carried out, figures regrouped).\n    If the passages hold nothing of that kind, return an empty list.\n'

HL_PROMPT = """Below are passages from an Indian company's quarterly financial results filing (notes, auditor's report, press text).
Return ONLY a JSON object with one key:
""" + HL_SPEC + """No emojis."""


async def _post_yielding(url: str, body: dict):
    """A background model call that steps aside for you: it waits while you are asking something, and if you ask
    while it is running it is cancelled (Ollama stops at once when the request is dropped) and run again after."""
    while True:
        while ai.user_busy():
            await asyncio.sleep(1)
        async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as c:
            task = asyncio.create_task(c.post(url, json=body))
            while not task.done():
                await asyncio.sleep(0.3)
                if ai.user_busy():
                    task.cancel()
                    break
            if task.cancelled() or not task.done():
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                continue                      # you asked something: wait, then do this read again
            return task.result()


async def _chat(cfg: dict, content: str) -> dict:
    body = {"model": cfg["model"], "stream": False, "format": "json", "keep_alive": cfg["keep_alive"], "think": False,
            "options": {"num_ctx": cfg["num_ctx"], "temperature": 0},
            "messages": [{"role": "user", "content": content}]}
    r = await _post_yielding(cfg["url"] + "/api/chat", body)
    if r.status_code == 400:
        body.pop("think", None)
        r = await _post_yielding(cfg["url"] + "/api/chat", body)
    r.raise_for_status()
    content = re.sub(r"<think>.*?</think>", "", r.json().get("message", {}).get("content", ""), flags=re.S)
    m = re.search(r"\{.*\}", content, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


async def _summarise(link: str) -> tuple[dict, str, float]:
    """Two focused reads: the figures from the results tables, then the points worth knowing from the notes."""
    cfg = ai.settings()
    title, text, pages = await ai._document(link)
    if len(text) < 1500:
        raise ValueError("the PDF is scanned images that could not be read; open the PDF")
    t0 = time.time()
    raw = await asyncio.to_thread(restable.parse, text)      # scans: once OCR has read the page, the table often adds up
    if raw:
        raw["source"] = "table"
        out = compute(raw)
        out["page"] = raw.get("page")
    else:
        tables, _ = await asyncio.to_thread(ai.select, text, QUERY, 10000)    # background job: reads more, accuracy over speed
        raw = await _chat(cfg, f"{PROMPT}\n\nPassages:\n{tables}")
        out = compute(raw)
    try:
        notes, _ = await asyncio.to_thread(ai.select, text, NOTES_QUERY, 6500)
        raw2 = await _chat(cfg, f"{HL_PROMPT}\n\nPassages:\n{notes}")
        out["highlights"] = highlights(raw2.get("highlights"), text)
    except Exception:
        out["highlights"] = []                   # the figures still stand without the notes
    out["ocr"] = "(scanned page, read by OCR)" in text
    # the filing's own title says which basis it is; the model often guesses
    head = text[:20000].lower()
    if "consolidated" not in head and out.get("source") != "table":
        out["basis"] = "Standalone"
    return out, cfg["model"], round(time.time() - t0, 1)


def fix_scale(symbol: str | None, f: dict) -> dict:
    """A PDF read in the wrong unit (lakh taken as crore) is off by exactly a power of ten. Compare with the
    company's last officially filed quarter; if the gap is a clean 10x, 100x or 1000x, scale the figures back."""
    if not symbol or not f or not f.get("revenue"):
        return f
    try:
        _b, rows = results._rows(symbol, None)
    except Exception:
        return f
    ref = next((r.get("revenue") for r in reversed(rows or []) if r.get("revenue")), None)
    if not ref:
        return f
    ratio = abs(f["revenue"]) / abs(ref)
    for k in (1000, 100, 10, 0.1, 0.01, 0.001):
        if k / 2.5 <= ratio <= k * 2.5:
            for key in ("revenue", "ebitda", "pat", "exceptional"):
                if f.get(key) is not None:
                    f[key] = f[key] / k
            f.setdefault("checks", []).append(f"units corrected: the PDF read was {k:g}x the company's last filed quarter")
            break
    return f


def verdict(symbol: str | None, f: dict, qe: str | None = None) -> dict | None:
    """How this result compares with the company's own recent run (not with analyst estimates, which we do not have).
    f holds revenue_yoy, pat_yoy, pat, ebitda_m_yoy_bps. With four earlier quarters on file the bar is the
    company's own average growth; without them it is plain year-on-year."""
    if not f or (f.get("revenue_yoy") is None and f.get("pat_yoy") is None):
        return None
    prior = []
    if symbol:
        try:
            _b, rows = results._rows(symbol, f.get("basis") if f.get("basis") in ("Consolidated", "Standalone") else None)
            prior = [r for r in rows if not qe or r["qe"] < qe][-4:] if rows else []
            if not qe and rows and len(rows) > 1:
                prior = rows[-5:-1]
        except Exception:
            prior = []

    def avg(key):
        v = [r[key] for r in prior if r.get(key) is not None and abs(r[key]) < 400]
        return sum(v) / len(v) if len(v) >= 3 else None

    score, why = 0, []
    rv, base = f.get("revenue_yoy"), avg("revenue_yoy")
    if rv is not None:
        if base is not None:
            if rv - base >= 5:
                score += 1
                why.append(f"revenue growth {rv:+.0f}% against {base:+.0f}% average of the last four quarters")
            elif rv - base <= -5:
                score -= 1
                why.append(f"revenue growth {rv:+.0f}% against {base:+.0f}% average of the last four quarters")
        elif rv >= 15:
            score += 1
            why.append(f"revenue up {rv:.0f}% on last year")
        elif rv <= -5:
            score -= 1
            why.append(f"revenue down {abs(rv):.0f}% on last year")
    pv, pbase, pat = f.get("pat_yoy"), avg("pat_yoy"), f.get("pat")
    if pat is not None and pv is not None and pat < 0 and pv < 0:
        score -= 2
        why.append("a loss this period")
    elif pv is not None:
        if pbase is not None:
            if pv - pbase >= 15:
                score += 1
                why.append(f"profit growth {pv:+.0f}% against {pbase:+.0f}% average of the last four quarters")
            elif pv - pbase <= -15:
                score -= 1
                why.append(f"profit growth {pv:+.0f}% against {pbase:+.0f}% average of the last four quarters")
        elif pv >= 20:
            score += 1
            why.append(f"profit up {pv:.0f}% on last year")
        elif pv <= -10:
            score -= 1
            why.append(f"profit down {abs(pv):.0f}% on last year")
    mb = f.get("ebitda_m_yoy_bps")
    if mb is not None:
        if mb >= 100:
            score += 1
            why.append(f"EBITDA margin up {mb:.0f}bp on last year")
        elif mb <= -100:
            score -= 1
            why.append(f"EBITDA margin down {abs(mb):.0f}bp on last year")
    if pat is not None and pat < 0 and score > 0:
        score = 0                                 # a loss-making quarter is never called strong, however fast sales grew
        why.append("still loss-making")
    label = "STRONG" if score >= 2 else "ABOVE TREND" if score == 1 else "IN LINE" if score == 0 else "BELOW TREND" if score == -1 else "WEAK"
    return {"label": label, "score": score, "why": why[:3], "against": "its own last four quarters" if base is not None or pbase is not None else "last year only"}


def _rows_in_window() -> list[tuple]:
    since = time.time() - LOOKBACK_H * 3600
    return nse.db.execute(
        "SELECT f.key, f.symbol, f.company, f.link, f.published, f.source, s.state, COALESCE(s.tries, 0) FROM results_filed f "
        "LEFT JOIN result_summary s ON s.key = f.key WHERE f.seen > ? ORDER BY f.published DESC", (since,)).fetchall()


def _one_per_company(rows: list[tuple], finished: tuple) -> list[tuple]:
    """A company that files the same results on NSE and BSE is read once."""
    done_ids = {f"{sym or company}|{pub[:10]}" for _k, sym, company, _l, pub, _s, state, tries in rows
                if state in finished or (state == "retry" and tries >= 3)}
    seen, out = set(), []
    for key, sym, company, link, pub, src, state, tries in rows:
        ident = f"{sym or company}|{pub[:10]}"
        if ident in done_ids or ident in seen or not (link and link.lower().endswith(".pdf")):
            continue
        if state in finished or (state == "retry" and tries >= 3):
            continue
        seen.add(ident)
        out.append((key, sym, company, link, pub, src, state))
    return out


def _fast_queue() -> list[tuple]:
    """Filings nobody has looked at yet: the table reader takes these within seconds, newest first."""
    rows = [r for r in _one_per_company(_rows_in_window(), ("done", "error", "fast", "slow")) if r[6] is None]
    from . import notify
    watch = notify._watch()
    rows.sort(key=lambda t: (t[1] not in watch, -_ts(t[4])))
    return rows


def _queue() -> list[tuple]:
    """Work for the model: filings the table reader could not read (figures still missing) come first,
    then highlights for those it could. Your names first within each, then newest first."""
    from . import notify
    rows = [r for r in _one_per_company(_rows_in_window(), ("done", "error")) if r[6] in ("slow", "fast", "retry")]
    watch = notify._watch()
    cutoff = time.time() - MODEL_WITHIN_H * 3600
    rows = [r for r in rows if r[1] in watch or _ts(r[4]) > cutoff]       # a backlog older than this is left to NSE's own figures
    rows.sort(key=lambda t: (t[1] not in watch, t[6] == "fast", -_ts(t[4])))
    return [(k, sym, company, link, pub, src, state) for k, sym, company, link, pub, src, state in rows]


def _ts(published: str) -> float:
    try:
        return time.mktime(time.strptime(published, "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError):
        return 0


_FAST_POOL = None


def _fast_pool():
    """Its own process for plain text extraction, so a slow OCR job never holds up the fast lane."""
    global _FAST_POOL
    if _FAST_POOL is None:
        from concurrent.futures import ProcessPoolExecutor
        _FAST_POOL = ProcessPoolExecutor(max_workers=1, initializer=pdftext.watch_parent)
    return _FAST_POOL


async def _text_fast(link: str) -> str:
    """The PDF's own text (no OCR). Kept for the model lane only when the PDF is not a scan."""
    row = nse.db.execute("SELECT text FROM doc_text WHERE src = ?", (link,)).fetchone()
    if row:
        return row[0]
    async with httpx.AsyncClient(timeout=90, follow_redirects=True, headers=concalls.HEADERS) as c:
        r = await c.get(link)
    if r.status_code != 200 or r.content[:4] != b"%PDF":
        raise ValueError("The link is not a downloadable PDF")
    global _FAST_POOL
    try:
        pages = await asyncio.get_running_loop().run_in_executor(_fast_pool(), pdftext.pages, r.content, 900, False)
    except Exception as exc:
        if type(exc).__name__ != "BrokenProcessPool":
            raise
        _FAST_POOL = None
        pages = await asyncio.get_running_loop().run_in_executor(_fast_pool(), pdftext.pages, r.content, 900, False)
    text = "\n".join(f"[p{i + 1}] {t}" for i, t in enumerate(pages))
    blank = sum(1 for t in pages if len(t.strip()) < 200)
    if pages and blank < max(1, len(pages) * 0.3) and len(text) >= 300:       # a text PDF: no OCR will be needed later
        nse.db.execute("REPLACE INTO doc_text VALUES (?, ?, ?, ?, ?)", (link, link.rsplit("/", 1)[-1], len(pages), text, time.time()))
        nse.db.commit()
    return text


def _announce(sym, company, src, link, pub, data) -> None:
    if time.time() - _ts(pub) < SEND_WITHIN_H * 3600:     # fresh filings only, never the backlog
        for hook in summary_hooks:
            try:
                hook(sym, company, src, link, pub, data)
            except Exception:
                pass


async def fast_forever() -> None:
    """The fast lane: read the results table with code the moment a filing lands. No model, a second or two."""
    await asyncio.sleep(12)
    while True:
        try:
            queue = await asyncio.to_thread(_fast_queue)
            if not queue:
                await asyncio.sleep(2)
                continue
            async def one(key, sym, company, link, pub, src):
                t0 = time.time()
                try:
                    text = await _text_fast(link)
                    raw = await asyncio.to_thread(restable.parse, text)
                    if raw:
                        raw["source"] = "table"
                        data = compute(raw)
                        data["page"] = raw.get("page")
                        data["hl_pending"] = True
                        if sym:
                            react.want(sym)
                            try:                 # a few seconds for the earlier quarters, so the verdict has a trend to judge against
                                await asyncio.wait_for(results.ensure_history(sym), 8)
                            except Exception:
                                pass
                        data = fix_scale(sym, data)
                        data["verdict"] = verdict(sym, data)
                        nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                                       (key, "fast", json.dumps(data), None, "table reader", round(time.time() - t0, 1), time.time()))
                        status["fast"] = status.get("fast", 0) + 1
                        _announce(sym, company, src, link, pub, data)
                    else:
                        nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, 0)", (key, "slow", None, None, None, None, time.time()))
                except ValueError as exc:
                    nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, 0)", (key, "error", None, str(exc), None, None, time.time()))
                except Exception as exc:          # could not fetch it right now: the model lane will retry
                    nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                                   (key, "retry", None, f"{type(exc).__name__}: {exc}"[:200], None, None, time.time()))
                nse.db.commit()

            await asyncio.gather(*(one(*item[:6]) for item in queue[:4]))
        except Exception as exc:
            status["last_error"] = f"fast lane: {type(exc).__name__}"
            await asyncio.sleep(10)


async def _highlights_only(link: str) -> list[dict]:
    cfg = ai.settings()
    _title, text, _pages = await ai._document(link)
    notes, _ = await asyncio.to_thread(ai.select, text, NOTES_QUERY, 6500)
    raw = await _chat(cfg, f"{HL_PROMPT}\n\nPassages:\n{notes}")
    return highlights(raw.get("highlights"), text)


async def run_forever() -> None:
    """The model lane: figures for filings the table reader could not read (scans, odd layouts), then highlights."""
    await asyncio.sleep(25)
    while True:
        try:
            queue = await asyncio.to_thread(_queue)
            if not queue:
                await asyncio.sleep(5)
                continue
            st = await ai.status()
            if not (st["reachable"] and st["model_present"]):
                status["last_error"] = "Ollama is not running" if not st["reachable"] else f"{st['model']} is not installed"
                await asyncio.sleep(30)
                continue
            key, sym, company, link, pub, src, state = queue[0]
            status["current"] = sym or company
            try:
                if state == "fast":                # the figures are in; add what stands out from the notes
                    t0 = time.time()
                    row = nse.db.execute("SELECT data FROM result_summary WHERE key = ?", (key,)).fetchone()
                    data = json.loads(row[0]) if row and row[0] else {}
                    try:
                        data["highlights"] = await _highlights_only(link)
                    except ValueError:
                        data["highlights"] = []
                    data["hl_pending"] = False
                    nse.db.execute("UPDATE result_summary SET state = 'done', data = ?, ts = ? WHERE key = ?", (json.dumps(data), time.time(), key))
                    status["done"] += 1
                    if data["highlights"]:
                        for hook in highlight_hooks:
                            try:
                                hook(sym, company, src, link, pub, data)
                            except Exception:
                                pass
                else:
                    data, model, secs = await _summarise(link)
                    if sym:
                        react.want(sym)
                        try:
                            await asyncio.wait_for(results.ensure_history(sym), 8)
                        except Exception:
                            pass
                    data = fix_scale(sym, data)
                    data["verdict"] = verdict(sym, data)
                    nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                                   (key, "done", json.dumps(data), None, model, secs, time.time()))
                    status["done"] += 1
                    _announce(sym, company, src, link, pub, data)
                status["last_error"] = None
            except ValueError as exc:            # not a PDF, scanned images, unreadable
                nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                               (key, "error", None, str(exc), None, None, time.time()))
            except Exception as exc:              # network or model hiccup: try again later
                tries = (nse.db.execute("SELECT tries FROM result_summary WHERE key = ?", (key,)).fetchone() or [0])[0]
                if state == "fast":               # keep the figures; just stop retrying the highlights after a few goes
                    nse.db.execute("UPDATE result_summary SET tries = ?, state = ? WHERE key = ?", (tries + 1, "done" if tries >= 2 else "fast", key))
                else:
                    nse.db.execute("REPLACE INTO result_summary VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                   (key, "retry", None, f"{type(exc).__name__}: {exc}"[:200], None, None, time.time(), tries + 1))
                status["last_error"] = type(exc).__name__
                await asyncio.sleep(10)
            nse.db.commit()
            status["current"] = None
        except Exception as exc:
            status["last_error"] = type(exc).__name__
            await asyncio.sleep(15)


def feed(hours: float = LOOKBACK_H, limit: int = 80) -> dict:
    """Newest results first: structured NSE figures where filed, else the model's read of the PDF."""
    since = time.time() - hours * 3600
    xbrl = {r["symbol"]: r for r in results.latest(hours + 12)["items"]}
    rows = nse.db.execute(
        "SELECT f.key, f.symbol, f.company, f.source, f.link, f.published, s.state, s.data, s.error, s.model, s.seconds "
        "FROM results_filed f LEFT JOIN result_summary s ON s.key = f.key WHERE f.seen > ? ORDER BY f.published DESC", (since,)).fetchall()
    queue = [t[0] for t in _queue()]
    from . import notify
    notify_watch = notify._watch()
    by_id, out = {}, []
    for key, sym, company, source, link, pub, state, data, error, model, secs in rows:
        ident = f"{sym or company}|{pub[:10]}"
        item = {"key": key, "symbol": sym, "company": company, "source": source, "link": link, "published": pub,
                "state": state or "queued", "data": json.loads(data) if data else None, "error": error, "model": model, "seconds": secs}
        if item["state"] == "slow":
            item["state"] = "queued" if (sym in notify_watch or _ts(pub) > time.time() - MODEL_WITHIN_H * 3600) else "skipped"
        if item["state"] == "retry" and not (sym in notify_watch or _ts(pub) > time.time() - MODEL_WITHIN_H * 3600):
            item["state"] = "skipped"
        if item["state"] == "fast":
            item["state"] = "done"
        if item["state"] in ("queued", "retry"):
            item["ahead"] = queue.index(key) if key in queue else None
            if status["current"] and status["current"] == (sym or company) and item["ahead"] == 0:
                item["state"] = "reading"
        x = xbrl.get(sym)
        if x and x["seen"] >= _ts(pub) - 6 * 3600:
            item["xbrl"] = {k: x.get(k) for k in ("qe", "basis", "bank", "revenue", "revenue_yoy", "revenue_qoq", "ebitda", "ebitda_yoy",
                                                  "ebitda_qoq", "ebitda_m", "pat", "pat_yoy", "pat_qoq", "pat_m", "eps", "eps_yoy", "eps_qoq",
                                                  "nii", "nii_yoy", "nii_qoq", "exceptional")}
        if item.get("xbrl"):
            item["verdict"] = verdict(sym, item["xbrl"], item["xbrl"].get("qe")) or (item["data"] or {}).get("verdict")
        else:
            item["verdict"] = (item["data"] or {}).get("verdict") or (verdict(sym, item["data"]) if item["data"] else None)
        if sym:
            item["px"] = react.reaction(sym, pub)
        prev = by_id.get(ident)
        if prev:                                    # same company filed on NSE and BSE: keep the richer one
            if (item["data"] and not prev["data"]) or (prev["state"] == "error" and item["state"] != "error"):
                out[out.index(prev)] = item
                by_id[ident] = item
            continue
        by_id[ident] = item
        out.append(item)
    return {"items": out[:limit], "status": status, "queued": len(queue)}


_cache = {"at": 0.0, "data": None}


async def feed_forever() -> None:
    """Rebuild the feed every 5 s in the background, so the window never waits on the database."""
    while True:
        try:
            _cache["data"] = await asyncio.to_thread(feed)
            _cache["at"] = time.time()
        except Exception as exc:
            status["last_error"] = f"feed: {type(exc).__name__}"
        await asyncio.sleep(5)


async def cached_feed() -> dict:
    if _cache["data"] is None or time.time() - _cache["at"] > 60:
        return await asyncio.to_thread(feed)
    return {**_cache["data"], "status": status}
