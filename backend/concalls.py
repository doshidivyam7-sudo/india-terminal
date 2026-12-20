"""Concall library: earnings-call transcripts filed with NSE, stored and searchable.

Transcripts are read for the companies you follow (watchlist, funnel and portfolio): the last
eight of each going back to 2024, and every new one as it is filed. The PDF text is kept, the
file is not. Upcoming calls are picked out of the "con. call" intimations companies file.
"""
import asyncio
import io
import re
import time
from datetime import datetime, timedelta

import httpx

from . import notify, nse

TRANSCRIPT = "(summary LIKE '%ranscript%') AND (summary LIKE '%all%' OR summary LIKE '%earning%' OR summary LIKE '%onference%' OR summary LIKE '%Investor%')"
nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS transcripts (
        link TEXT PRIMARY KEY, symbol TEXT, published TEXT, pages INTEGER, text TEXT, added REAL);
    CREATE VIRTUAL TABLE IF NOT EXISTS transcripts_fts USING fts5(
        symbol, text, content='transcripts', content_rowid='rowid', tokenize='unicode61 remove_diacritics 2');
    CREATE TRIGGER IF NOT EXISTS transcripts_ai AFTER INSERT ON transcripts BEGIN
        INSERT INTO transcripts_fts(rowid, symbol, text) VALUES (new.rowid, new.symbol, new.text);
    END;
    """
)
nse.db.commit()
status = {"state": "starting", "stored": 0, "last_run": None, "reading": None}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}
_failed: set[str] = set()


def _pdf_text(data: bytes) -> tuple[int, str]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages[:80]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:
            parts.append("")
    text = re.sub(r"[ \t]+", " ", "\n".join(parts))
    return len(reader.pages), re.sub(r"\n\s*\n+", "\n", text).strip()


def candidates(symbols: list[str], per_symbol: int = 8) -> list[tuple]:
    out = []
    for sym in symbols:
        rows = nse.db.execute(
            f"SELECT link, symbol, published FROM filings WHERE symbol = ? AND {TRANSCRIPT} AND link LIKE '%.pdf' "
            "AND published >= '2024-01-01' ORDER BY published DESC LIMIT ?", (sym, per_symbol)).fetchall()
        out += [r for r in rows if r[0] not in _failed and not nse.db.execute("SELECT 1 FROM transcripts WHERE link = ?", (r[0],)).fetchone()]
    out.sort(key=lambda r: r[2], reverse=True)
    return out


async def run_forever() -> None:
    await asyncio.sleep(60)
    async with httpx.AsyncClient(headers=HEADERS, timeout=60, follow_redirects=True) as client:
        while True:
            todo = candidates(sorted(notify._watch()))
            status.update(state="reading" if todo else "up to date", last_run=time.time())
            for link, sym, published in todo[:20]:
                status["reading"] = sym
                try:
                    r = await client.get(link)
                    if r.status_code == 200 and r.content[:4] == b"%PDF" and len(r.content) < 40e6:
                        pages, text = await asyncio.to_thread(_pdf_text, r.content)
                        if len(text) > 500:
                            nse.db.execute("INSERT OR IGNORE INTO transcripts VALUES (?, ?, ?, ?, ?, ?)", (link, sym, published, pages, text, time.time()))
                            nse.db.commit()
                        else:
                            _failed.add(link)      # scanned image, nothing to read
                    else:
                        _failed.add(link)
                except Exception:
                    pass
                await asyncio.sleep(3)
            status["reading"] = None
            status["stored"] = nse.db.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0]
            await asyncio.sleep(600)


# ---------------------------------------------------------------- every transcript filed since 2021, all companies
try:
    nse.db.execute("ALTER TABLE transcripts ADD COLUMN kind TEXT")
    nse.db.commit()
except Exception:
    pass                                            # already there
nse.db.executescript("CREATE TABLE IF NOT EXISTS transcripts_skip (link TEXT PRIMARY KEY, reason TEXT, at REAL);"
                     "CREATE INDEX IF NOT EXISTS transcripts_sym ON transcripts (symbol, published);")
nse.db.commit()
backfill = {"state": "waiting", "total": 0, "left": 0, "stored_run": 0, "skipped_run": 0, "started": None, "per_hour": None, "eta_h": None,
            "reading": None, "error": None}
NOT_CALL = re.compile(r"\begm\b|extra[- ]?ordinary general|postal ballot|court[- ]convened|creditors'? meeting|nclt|"
                      r"meeting of (the )?(equity )?shareholders convened|scheme of (amalgamation|arrangement)", re.I)
AGM = re.compile(r"annual general meeting|\bagm\b", re.I)
_bf_pool = None


def _bf_executor():
    global _bf_pool
    if _bf_pool is None:
        from concurrent.futures import ProcessPoolExecutor
        from . import pdftext
        _bf_pool = ProcessPoolExecutor(max_workers=1, initializer=pdftext.watch_parent)
    return _bf_pool


def backfill_todo() -> list[tuple]:
    """Every transcript filing since 2021 not yet stored or skipped: your names first, then newest first."""
    from . import redflags
    have = {r[0] for r in nse.db.execute("SELECT link FROM transcripts").fetchall()}
    have |= {r[0] for r in nse.db.execute("SELECT link FROM transcripts_skip").fetchall()}
    watch, seen, out = notify._watch(), set(), []
    for link, sym, company, published, summary in nse.db.execute(
            "SELECT link, symbol, company, published, summary FROM filings WHERE published >= '2021-01-01' AND link LIKE '%.pdf' "
            "AND (summary LIKE '%ranscript%' OR summary LIKE '%TRANSCRIPT%') ORDER BY published DESC").fetchall():
        if link in have or link in seen or NOT_CALL.search(summary or ""):
            continue
        seen.add(link)
        sym = sym or redflags._symbol(company or "")
        if not sym:
            continue
        out.append((link, sym, published, "AGM" if AGM.search(summary or "") else "CALL"))
    out.sort(key=lambda r: (r[1] not in watch, r[2] < "2024-01-01", ""), reverse=False)
    mine = [r for r in out if r[1] in watch]
    rest = sorted((r for r in out if r[1] not in watch), key=lambda r: r[2], reverse=True)
    return mine + rest


def _skip(link: str, reason: str) -> None:
    nse.db.execute("INSERT OR REPLACE INTO transcripts_skip VALUES (?, ?, ?)", (link, reason, time.time()))
    nse.db.commit()


async def backfill_forever() -> None:
    """Reads every concall transcript filed since 2021, one PDF at a time with a pause between, so it never strains
    the exchange site or the computer. About 19,000 files: a day or so the first time, then only new ones."""
    from . import ai
    await asyncio.sleep(240)
    async with httpx.AsyncClient(headers=HEADERS, timeout=60, follow_redirects=True) as client:
        while True:
            try:
                backfill["state"] = "listing"
                todo = await asyncio.to_thread(backfill_todo)
                backfill.update(total=backfill["total"] or len(todo), left=len(todo), started=backfill["started"] or time.time(),
                                state="reading" if todo else "complete")
                t0, n0, refused = time.time(), 0, 0
                for link, sym, published, kind in todo[:500]:          # re-list every 500 so new filings and your new names come first
                    while ai.user_busy():                               # you are asking the AI something: wait
                        await asyncio.sleep(5)
                    backfill["reading"] = f"{sym} {published[:10]}"
                    try:
                        r = await client.get(link)
                    except Exception:
                        await asyncio.sleep(10)
                        continue
                    if r.status_code in (403, 429, 503):               # the site is pushing back: stop for a while
                        refused += 1
                        backfill["error"] = f"exchange site said {r.status_code}; pausing"
                        await asyncio.sleep(600 * min(refused, 6))
                        continue
                    refused = 0
                    backfill["error"] = None
                    if r.status_code != 200 or r.content[:4] != b"%PDF":
                        await asyncio.to_thread(_skip, link, f"http {r.status_code}")
                    elif len(r.content) > 40e6:
                        await asyncio.to_thread(_skip, link, "too large")
                    else:
                        try:
                            pages, text = await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(_bf_executor(), _pdf_text, r.content), 120)
                        except Exception:
                            pages, text = 0, ""
                        if len(text) > 500:
                            await asyncio.to_thread(lambda: (nse.db.execute(
                                "INSERT OR IGNORE INTO transcripts (link, symbol, published, pages, text, added, kind) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (link, sym, published, pages, text, time.time(), kind)), nse.db.commit()))
                            backfill["stored_run"] += 1
                        else:
                            await asyncio.to_thread(_skip, link, "no text (scanned)")
                            backfill["skipped_run"] += 1
                    n0 += 1
                    backfill["left"] = max(0, backfill["left"] - 1)
                    rate = n0 / max(1.0, time.time() - t0) * 3600
                    backfill.update(per_hour=round(rate), eta_h=round(backfill["left"] / rate, 1) if rate else None)
                    await asyncio.sleep(1.5)
                backfill["reading"] = None
                status["stored"] = await asyncio.to_thread(lambda: nse.db.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0])
                if not todo:
                    await asyncio.sleep(3600)
            except Exception as exc:
                backfill["error"] = type(exc).__name__
                await asyncio.sleep(120)


def coverage() -> dict:
    rows = nse.db.execute("SELECT substr(published, 1, 4), COUNT(*), COUNT(DISTINCT symbol) FROM transcripts GROUP BY 1 ORDER BY 1").fetchall()
    return {"years": [{"year": y, "transcripts": n, "companies": c} for y, n, c in rows],
            "total": sum(r[1] for r in rows), "companies": nse.db.execute("SELECT COUNT(DISTINCT symbol) FROM transcripts").fetchone()[0],
            "backfill": backfill}


def library(symbol: str | None) -> dict:
    sql = "SELECT symbol, published, pages, link, length(text) FROM transcripts"
    if symbol:
        sql = "SELECT symbol, published, pages, link, length(text) FROM transcripts INDEXED BY transcripts_sym"
    args = ()
    if symbol:
        sql += " WHERE symbol = ?"
        args = (symbol.upper(),)
    rows = [dict(zip(("symbol", "published", "pages", "link", "chars"), r)) for r in nse.db.execute(sql + " ORDER BY published DESC LIMIT 300", args).fetchall()]
    pending = len(candidates([symbol.upper()] if symbol else sorted(notify._watch())))
    return {"items": rows, "pending": pending, **status, "backfill": backfill}


def search(q: str, symbol: str | None = None, limit: int = 60) -> dict:
    terms = [t for t in re.findall(r'"[^"]+"|\S+', q) if t.strip('"')]
    if not terms:
        return {"items": []}
    match = " ".join(t if t.startswith('"') else '"' + re.sub(r'"', "", t) + '"*' for t in terms)
    sql = ("SELECT t.symbol, t.published, t.link, snippet(transcripts_fts, 1, '[[', ']]', ' … ', 28) FROM transcripts_fts "
           "JOIN transcripts t ON t.rowid = transcripts_fts.rowid WHERE transcripts_fts MATCH ?")
    args = [match]
    if symbol:
        sql += " AND t.symbol = ?"
        args.append(symbol.upper())
    sql += " ORDER BY t.published DESC LIMIT ?"
    try:
        rows = nse.db.execute(sql, (*args, limit)).fetchall()
    except Exception as exc:
        return {"items": [], "error": f"Could not search: {exc}"}
    return {"items": [dict(zip(("symbol", "published", "link", "snippet"), r)) for r in rows]}


DATE_PATTERNS = [
    (r"(\d{1,2})(?:st|nd|rd|th)?[\s\-/.]+([A-Za-z]{3,9})[\s\-/.,]+(\d{4})", "dmy"),
    (r"([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", "mdy"),
    (r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", "num"),
]


def _dates(text: str) -> list[str]:
    out = []
    for pat, kind in DATE_PATTERNS:
        for m in re.finditer(pat, text):
            try:
                if kind == "dmy":
                    d = datetime.strptime(f"{m.group(1)} {m.group(2)[:3].title()} {m.group(3)}", "%d %b %Y")
                elif kind == "mdy":
                    d = datetime.strptime(f"{m.group(2)} {m.group(1)[:3].title()} {m.group(3)}", "%d %b %Y")
                else:
                    d = datetime.strptime(f"{m.group(1)}/{m.group(2)}/{m.group(3)}", "%d/%m/%Y")
                out.append(d.strftime("%Y-%m-%d"))
            except ValueError:
                continue
    return out


def upcoming(days: int = 10) -> list[dict]:
    """Calls companies have announced, dated today or later."""
    today = datetime.now().strftime("%Y-%m-%d")
    horizon = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")
    since = (datetime.now() - timedelta(days=21)).strftime("%Y-%m-%d")
    follow = notify._watch()
    out, seen = [], set()
    for company, symbol, summary, link, published in nse.db.execute(
            "SELECT company, symbol, summary, link, published FROM filings WHERE published >= ? AND "
            "(summary LIKE '%on. Call%' OR summary LIKE '%onference call%' OR summary LIKE '%arnings call%' OR summary LIKE '%arnings Call%') "
            "AND summary NOT LIKE '%ranscript%' AND summary NOT LIKE '%ecording%' ORDER BY published DESC", (since,)).fetchall():
        when = sorted(d for d in _dates(summary) if today <= d <= horizon)
        if not when:
            continue
        key = (symbol or company, when[0])
        if key in seen:
            continue
        seen.add(key)
        out.append({"date": when[0], "symbol": symbol, "company": company, "summary": summary[:300], "link": link,
                    "follow": symbol in follow})
    out.sort(key=lambda e: (e["date"], not e["follow"], e["company"]))
    return out
