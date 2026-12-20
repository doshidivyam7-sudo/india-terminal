"""Governance red flags, raised the moment the filing lands: auditor and key-officer exits, rating downgrades,
defaults, fraud, insolvency, forensic audits, delayed results, qualified audit opinions, promoter pledges.

Each rule reads NSE's own filing category (the text before " | ") and the filing's words. Credit-rating revisions
do not say up or down in the title, so the rating letter is opened and read for the direction."""
import asyncio
import re
import time

import httpx

from . import concalls, nse, pdftext

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS redflags (
        id TEXT PRIMARY KEY, symbol TEXT, company TEXT, published TEXT, code TEXT, label TEXT, severity TEXT,
        detail TEXT, link TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS redflags_pub ON redflags (published);
    CREATE INDEX IF NOT EXISTS redflags_sym ON redflags (symbol, published);
    """
)
nse.db.commit()

listeners = []          # callables(flag dict) for alerts
status = {"history_done": False, "scanned": 0, "flags": 0, "ratings_read": 0}

# (code, label, severity, filing category pattern, words pattern, words that cancel it)
RULES = [
    ("AUDITOR_QUIT", "Statutory auditor resigned", "HIGH", r"resignation of statutory auditor|change in auditors|^resignation$|cessation",
     r"resign\w* (of )?(the )?(m/s\.? )?[\w&.,' -]{0,80}(statutory|joint statutory) auditors?|statutory auditors?[\w ,.'&-]{0,60}resign|auditors?[^.]{0,40}resign",
     r"internal auditor|secretarial auditor|cost auditor|tax auditor"),
    ("CFO_EXIT", "CFO left", "HIGH", r"resignation|cessation|change in directors|director/kmp",
     r"\b(cfo|chief financial officer|group cfo|finance director|director[- ]finance)\b", r"appoint\w* (of )?(mr|ms|mrs|dr)\.?[^.]{0,60}(as )?(the )?(cfo|chief financial)"),
    ("CEO_EXIT", "MD / CEO left", "HIGH", r"resignation|cessation",
     r"\b(managing director|ceo|chief executive officer|whole[- ]time director|executive chairman)\b", r"\bindependent\b|non[- ]executive|completion of (his|her) term|superannuat|subsidiary|step[- ]down"),
    ("CS_EXIT", "Company secretary left", "MED", r"resignation|cessation",
     r"company secretary|compliance officer", r"practi[cs]ing company secretary|secretarial auditor|scrutini[sz]er"),
    ("ID_EXIT", "Independent director resigned early", "MED", r"resignation of independent director|resignation|cessation",
     r"independent director", r"completion of (his|her|the) (second )?(term|tenure)|superannuat|attain\w* the age|death|demise|passed away"),
    ("RATING_CUT", "Credit rating revised", "MED", r"credit rating- ?revision|credit rating",
     r"revision|downgrad|revised? (?:the )?(?:rating|outlook)|outlook[^.]{0,30}negative|rating watch with negative|issuer not cooperating", r"upgrad|outlook[^.]{0,30}positive|reaffirm|inaugural|assigned"),
    ("DEFAULT", "Default on interest or principal", "HIGH", r"defaults? on payment of interest|default in (the )?(re)?payment of (interest|principal)",
     r"default|delay in (the )?payment|not paid|unable to (pay|service)", r""),
    ("FRAUD", "Fraud, default or arrest disclosed", "HIGH", r"fraud/default/arrest|frauds/default",
     r".", r""),
    ("INSOLVENCY", "Insolvency proceedings", "HIGH", r"corporate insolvency resolution process|insolvency",
     r"admit|initiat|commence|nclt|resolution professional|petition|application", r"committee of creditors meeting|postpone"),
    ("FORENSIC", "Forensic audit", "HIGH", r"forensic audit|forensic",
     r".", r""),
    ("LATE_RESULTS", "Results delayed", "HIGH", r"reasons for delayed/non-submission|delay(ed)? in submission|non-submission",
     r".", r""),
    ("QUALIFIED", "Qualified audit opinion", "HIGH", r"impact of audit qualification|audit qualification|financial result",
     r"qualified opinion|basis for qualified|adverse opinion|disclaimer of opinion|except for the (possible )?effects", r"unmodified|unqualified|no qualification|not qualified|nil qualification|not applicable"),
    ("PLEDGE", "Promoter pledge or encumbrance created", "MED", r"encumbrance|pledge|reg\.? ?31|regulation 31",
     r"creat\w* (of )?(pledge|encumbrance)|pledg\w* (of )?shares|encumbrance", r"release|revoc|invoc"),
    ("PENALTY", "Penalty, demand or regulatory action", "MED", r"action\(s\)|penalt|order|show cause|demand|fines/penalties",
     r"penalt|show cause|demand (notice|order)|levied|imposed|sebi order|adjudicat|search (and|&) seizure|raid", r"nil|no impact"),
]
_CMP = [(c, l, s, re.compile(cat, re.I), re.compile(w, re.I), re.compile(x, re.I) if x else None) for c, l, s, cat, w, x in RULES]
_PREFILTER = ("resign", "cessation", "auditor", "rating", "default", "fraud", "insolvency", "forensic", "delay", "qualif",
              "pledge", "encumbrance", "penalt", "show cause", "demand", "search", "seizure", "raid", "order")


def classify(summary: str) -> list[tuple[str, str, str]]:
    """[(code, label, severity)] for one filing's summary."""
    s = re.sub(r"^BSE \d+ \| ", "", summary or "")
    head, _, rest = s.partition(" | ")
    if not rest:                                  # BSE titles and RSS items have no category: match the whole text
        head, rest = s, s
    low = s.lower()
    if not any(w in low for w in _PREFILTER):
        return []
    out = []
    for code, label, sev, cat, words, cancel in _CMP:
        if not cat.search(head) and not cat.search(rest[:160]):
            continue
        if not words.search(rest):
            continue
        if cancel and cancel.search(rest):
            continue
        out.append((code, label, sev))
    # one filing, one headline flag: the auditor quitting outranks a generic "resignation"
    codes = {c for c, _, _ in out}
    if "AUDITOR_QUIT" in codes or "CFO_EXIT" in codes or "CEO_EXIT" in codes:
        out = [o for o in out if o[0] not in ("CS_EXIT", "ID_EXIT")] or out
    if "CFO_EXIT" in codes and "CEO_EXIT" in codes:
        out = [o for o in out if o[0] != "CEO_EXIT"]
    return out[:2]


def _detail(summary: str) -> str:
    s = re.sub(r"^BSE \d+ \| ", "", summary or "")
    s = re.sub(r"^[^|]*\|\s*", "", s) if " | " in s else s
    s = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", s, flags=re.I)
    return s.strip()[:300]


def _symbol(company: str | None) -> str | None:
    """BSE filings carry only the company name: find its NSE symbol."""
    from . import universe
    name = re.sub(r"\s+(ltd|limited)\.?$", "", (company or "").strip(), flags=re.I)
    return universe.symbol_for_name(company or "") or universe.symbol_for_name(name) or universe.symbol_for_name(name + " Limited")


def fill_symbols() -> int:
    """Give flags stored without a symbol (BSE filings) their NSE symbol."""
    n = 0
    for fid, company in nse.db.execute("SELECT id, company FROM redflags WHERE symbol IS NULL OR symbol = ''").fetchall():
        sym = _symbol(company)
        if sym:
            nse.db.execute("UPDATE redflags SET symbol = ? WHERE id = ?", (sym, fid))
            n += 1
    nse.db.commit()
    return n


def _store(fid, symbol, company, published, link, summary, live: bool) -> int:
    symbol = symbol or _symbol(company)
    n = 0
    for code, label, sev in classify(summary):
        key = f"{fid}|{code}"
        # the same event often arrives three times (NSE's list, NSE's feed, BSE): one flag per company, kind and day
        if nse.db.execute("SELECT 1 FROM redflags WHERE code = ? AND substr(published, 1, 10) = ? AND ((symbol = ? AND symbol IS NOT NULL) OR company = ?) LIMIT 1",
                          (code, (published or "")[:10], symbol, company)).fetchone():
            continue
        cur = nse.db.execute("INSERT OR IGNORE INTO redflags VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                             (key, symbol, company, published, code, label, sev, _detail(summary), link, time.time()))
        if cur.rowcount:
            n += 1
            if live:
                flag = {"id": key, "symbol": symbol, "company": company, "published": published, "code": code, "label": label,
                        "severity": sev, "detail": _detail(summary), "link": link}
                for fn in listeners:
                    try:
                        fn(flag)
                    except Exception:
                        pass
    return n


def on_filing(symbol, company, summary, published, link="", source="NSE") -> None:
    """Called for every new filing as it is stored."""
    fid = f"{source}:{link or (symbol or company) + published}"
    if _store(fid, symbol, company, published, link, summary, live=True):
        nse.db.commit()
        status["flags"] += 1


def scan_history() -> int:
    """Flag everything already stored, once (about a minute over a million filings)."""
    like = " OR ".join(f"lower(summary) LIKE '%{w}%'" for w in _PREFILTER)
    n = 0
    top = nse.db.execute("SELECT MAX(rowid) FROM filings").fetchone()[0] or 0
    for lo in range(0, top + 1, 20000):          # in slices, so the server's other requests get the database in between
        rows = nse.db.execute(f"SELECT id, symbol, company, summary, link, published FROM filings WHERE rowid > ? AND rowid <= ? AND ({like})",
                              (lo, lo + 20000)).fetchall()
        for fid, symbol, company, summary, link, published in rows:
            status["scanned"] += 1
            n += _store(fid, symbol, company, published, link, summary, live=False)
        nse.db.commit()
        time.sleep(0.2)
    nse.db.commit()
    status.update(history_done=True, flags=status["flags"] + n)
    return n


# ---- ratings: open the letter and read the direction
UP = re.compile(r"upgrad|revised upward|outlook[^.]{0,40}(revised to |to )?positive|from [^.]{0,30} to [^.]{0,12}\+", re.I)
DOWN = re.compile(r"downgrad|revised downward|outlook[^.]{0,40}(revised to |to )?negative|rating watch with negative|"
                  r"issuer not cooperating|\(\s*inc\s*\)|suspend|withdrawn at the request", re.I)


async def _read_ratings() -> None:
    rows = nse.db.execute("SELECT id, link, symbol FROM redflags WHERE code = 'RATING_CUT' AND label = 'Credit rating revised' "
                          "AND published > datetime('now', '-120 day') AND link LIKE '%.pdf' ORDER BY published DESC LIMIT 25").fetchall()
    if not rows:
        return
    async with httpx.AsyncClient(timeout=60, follow_redirects=True, headers=concalls.HEADERS) as c:
        for key, link, _sym in rows:
            try:
                r = await c.get(link)
                if r.status_code != 200 or r.content[:4] != b"%PDF":
                    raise ValueError
                pages = await asyncio.to_thread(pdftext.pages, r.content, 20, False)
                text = " ".join(pages)[:30000]
                down, up = DOWN.search(text), UP.search(text)
                if down and not up:
                    nse.db.execute("UPDATE redflags SET label = 'Credit rating downgraded', severity = 'HIGH', detail = ? WHERE id = ?",
                                   (("Rating letter: " + text[max(0, down.start() - 80): down.end() + 120]).strip()[:300], key))
                elif up and not down:
                    nse.db.execute("UPDATE redflags SET label = 'Credit rating upgraded', severity = 'GOOD' WHERE id = ?", (key,))
                else:
                    nse.db.execute("UPDATE redflags SET label = 'Credit rating revised (direction unclear)' WHERE id = ?", (key,))
                status["ratings_read"] += 1
            except Exception:
                nse.db.execute("UPDATE redflags SET label = 'Credit rating revised (letter unreadable)' WHERE id = ?", (key,))
            nse.db.commit()
            await asyncio.sleep(2)


async def run_forever() -> None:
    await asyncio.sleep(40)
    if nse.cache_get("redflags:history:v1", 3650 * 86400) is None:     # finished once; re-running is safe (duplicates are ignored)
        await asyncio.to_thread(scan_history)
        nse.cache_put("redflags:history:v1", 1)
    status["history_done"] = True
    await asyncio.to_thread(fill_symbols)
    while True:
        try:
            await _read_ratings()
        except Exception:
            pass
        await asyncio.sleep(300)


def query(symbol: str | None = None, days: int = 30, severity: str | None = None, watch: set | None = None, limit: int = 400) -> dict:
    where, args = ["published > datetime('now', ?)"], [f"-{int(days)} day"]
    if symbol:
        where, args = ["symbol = ?"], [symbol.upper()]
    if severity:
        where.append("severity = ?")
        args.append(severity)
    keys = ("id", "symbol", "company", "published", "code", "label", "severity", "detail", "link")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM redflags WHERE {' AND '.join(where)} ORDER BY published DESC LIMIT ?", (*args, limit)).fetchall()]
    if watch is not None:
        for r in rows:
            r["mine"] = r["symbol"] in watch
    counts = dict(nse.db.execute("SELECT severity, COUNT(*) FROM redflags WHERE published > datetime('now', '-30 day') GROUP BY 1").fetchall())
    return {"items": rows, "last30": counts, **status}
