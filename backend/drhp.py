"""The IPO pipeline: offer documents published by SEBI, and a first read of each one.

SEBI lists draft offer documents (DRHP), red herring prospectuses (RHP) and final
prospectuses on three public pages. This module checks the draft list every 30
seconds (the other two every two minutes), stores what it finds, and reads each
new document: the cover page for the issue structure and bankers, and the
SEBI-mandated "Summary of the Offer Document" for business, objects, financials,
litigation and risks.

The analysis is text extraction with pattern matching, not judgement. It gets you
to the right pages quickly; it does not replace reading them.
"""
import asyncio
import html
import json
import logging
import re
import time
from datetime import datetime

import httpx

from . import nse

log = logging.getLogger("drhp")
BASE = "https://www.sebi.gov.in"
LISTS = {"DRHP": 10, "RHP": 11, "FINAL": 12}        # smid on SEBI's public-issues listing
LIST_URL = BASE + "/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid={smid}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
           "Accept": "text/html,application/xhtml+xml,application/pdf,*/*", "Accept-Language": "en-IN,en;q=0.9"}
PDF_DIR = nse.DATA_DIR / "offer_docs"
PDF_DIR.mkdir(exist_ok=True)
MAX_PDF = 120 * 1024 * 1024
READ_PAGES = 14          # cover and contents; sections are then read by page number

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS offer_docs (
        id TEXT PRIMARY KEY, kind TEXT, title TEXT, company TEXT, doc_type TEXT,
        date TEXT, url TEXT, pdf TEXT, first_seen REAL, backlog INTEGER, analysis TEXT);
    CREATE INDEX IF NOT EXISTS offer_docs_date ON offer_docs (date);
    """
)
nse.db.commit()
status = {"last_poll": None, "last_error": None, "polls": 0, "analysing": None}
offer_listeners: list = []      # callables(company, doc_type)

ROW_RE = re.compile(r"<td[^>]*>\s*([A-Z][a-z]{2} \d{1,2}, \d{4})\s*</td>\s*<td[^>]*>\s*<a[^>]+href=['\"]([^'\"]+)['\"][^>]*>(.*?)</a>", re.S)


TITLE_RE = re.compile(r"<td[^>]*>\s*([A-Z][a-z]{2} \d{1,2}, \d{4})\s*</td>\s*<td[^>]*>\s*<a[^>]+?href=['\"]([^'\"]+)['\"][^>]*?title=['\"]([^'\"]*)['\"]", re.S)


def _split_title(title: str) -> tuple[str, str]:
    """'SNVA Traveltech Limited – UDRHP' -> ('SNVA Traveltech Limited', 'UDRHP')."""
    m = re.match(r"^(.*?(?:Limited|Ltd\.?|LIMITED|LTD\.?))\s*[-–—:]*\s*(.*)$", title)
    if m and m.group(1).strip():
        return m.group(1).strip(" -–—"), (m.group(2).strip(" -–—") or "Offer document")
    parts = re.split(r"\s+[-–—]\s+", title)
    return (parts[0].strip(), parts[-1].strip()) if len(parts) > 1 else (title.strip(), "Offer document")


async def poll_list(client: httpx.AsyncClient, kind: str) -> int:
    r = await client.get(LIST_URL.format(smid=LISTS[kind]))
    r.raise_for_status()
    first_run = not nse.db.execute("SELECT 1 FROM offer_docs WHERE kind = ? LIMIT 1", (kind,)).fetchone()
    added, _ = await asyncio.to_thread(_store_rows, r.text, kind, first_run)
    return 0 if first_run else added


def _store_rows(page: str, kind: str, backlog: bool) -> tuple[int, str | None]:
    """Store the documents listed on one SEBI page; returns (new rows, oldest date on the page)."""
    added, oldest = 0, None
    # SEBI puts the document name in the link's title attribute, sometimes with stray markup after it.
    rows = [(d, h, t) for d, h, t in TITLE_RE.findall(page)]
    seen = {h for _, h, _ in rows}
    rows += [(d, h, t) for d, h, t in ROW_RE.findall(page) if h not in seen]
    for date_s, href, raw in rows:
        title = html.unescape(re.sub(r"<.*", "", raw, flags=re.S)).strip()
        m = re.search(r"_(\d+)\.html", href)
        if not title or not m:
            continue
        try:
            date = datetime.strptime(date_s, "%b %d, %Y").strftime("%Y-%m-%d")
        except ValueError:
            continue
        oldest = date if oldest is None or date < oldest else oldest
        company, doc_type = _split_title(title)
        cur = nse.db.execute(
            "INSERT OR IGNORE INTO offer_docs (id, kind, title, company, doc_type, date, url, first_seen, backlog) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (m.group(1), kind, title, company, doc_type, date, href if href.startswith("http") else BASE + href, time.time(), 1 if backlog else 0))
        added += cur.rowcount
    nse.db.commit()
    return added, oldest


# ---------------------------------------------------------------- reading a document
BANKERS = [
    "Kotak Mahindra Capital", "Axis Capital", "ICICI Securities", "JM Financial", "SBI Capital Markets", "IIFL Capital", "IIFL Securities",
    "Motilal Oswal Investment Advisors", "Nuvama Wealth Management", "HDFC Bank", "Citigroup Global Markets India", "Morgan Stanley India",
    "Goldman Sachs (India)", "J.P. Morgan India", "BofA Securities India", "Jefferies India", "Nomura Financial Advisory", "DAM Capital Advisors",
    "Avendus Capital", "Anand Rathi Advisors", "Equirus Capital", "Pantomath Capital Advisors", "Systematix Corporate Services", "Emkay Global",
    "Ambit Private", "UBS Securities India", "HSBC Securities and Capital Markets", "BNP Paribas", "Centrum Capital", "Choice Capital Advisors",
    "Unistone Capital", "Hem Securities", "Keynote Financial Services", "Monarch Networth Capital", "PL Capital Markets", "InCred Capital",
    "360 ONE WAM", "Intensive Fiscal Services", "Elara Capital", "YES Securities", "BOB Capital Markets", "IDBI Capital Markets",
    "Beeline Capital Advisors", "Gretex Corporate Services", "Narnolia Financial Services", "Corporate Capitalventures", "GYR Capital Advisors",
    "Fedex Securities", "Aryaman Financial Services", "Saffron Capital Advisors", "Swastika Investmart", "Sumedha Fiscal Services", "Smart Horizon Capital",
    "Cumulative Capital", "Arihant Capital Markets", "Expert Global Consultants", "Holani Consultants", "Indorient Financial Services", "Share India Capital",
]
REGISTRARS = ["KFin Technologies", "MUFG Intime", "Link Intime", "Bigshare Services", "Cameo Corporate Services", "Skyline Financial Services",
              "Maashitla Securities", "Purva Sharegistry", "Integrated Registry Management"]
# (label, pattern matched against the contents page, pages to read, characters to keep)
WANTED = [
    ("Summary of the offer document", r"SUMMARY OF THE (?:OFFER|ISSUE) DOCUMENT|(?:OFFER|ISSUE) DOCUMENT SUMMARY", 4, 6500),
    ("The offer", r"^THE (?:OFFER|ISSUE)$", 2, 3200),
    ("Objects of the offer", r"^OBJECTS OF THE (?:OFFER|ISSUE)", 2, 3800),
    ("Business overview", r"^(?:OUR )?BUSINESS(?: OVERVIEW)?$", 2, 3800),
    ("Financial summary", r"SUMMARY OF (?:RESTATED )?(?:CONSOLIDATED )?FINANCIAL (?:INFORMATION|STATEMENTS)", 3, 5000),
    ("Basis for offer price", r"BASIS (?:FOR|OF) (?:THE )?(?:OFFER|ISSUE) PRICE", 2, 3800),
    ("Capital structure", r"^CAPITAL STRUCTURE", 1, 2400),
    ("Financial indebtedness", r"FINANCIAL INDEBTEDNESS", 1, 2400),
    ("Outstanding litigation", r"OUTSTANDING LITIGATION", 2, 3400),
]


def _clean(t: str) -> str:
    t = t.replace(" ", " ").replace("`", "₹")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def _money(m: re.Match | None) -> str | None:
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else None


def _read_pdf(path) -> dict:
    """Blocking: pull text from the first pages and pick out the standard parts."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    total = len(reader.pages)
    pages = []
    for i in range(min(total, READ_PAGES)):
        try:
            pages.append(_clean(reader.pages[i].extract_text() or ""))
        except Exception:
            pages.append("")
    cover = "\n".join(pages[:4])
    flat = re.sub(r"\s+", " ", cover)
    facts = {}

    def grab(label, pattern, flags=re.I):
        m = re.search(pattern, flat, flags)
        if m:
            facts[label] = re.sub(r"\s+", " ", m.group(1)).strip(" .;,")[:260]
    grab("Corporate identity number", r"Corporate Identity Number\s*[:\-]?\s*([UL]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})")
    grab("Promoters", r"(?:OUR PROMOTERS?|PROMOTERS? OF OUR COMPANY)\s*[:\-]\s*(.{5,260}?)(?=\s(?:DETAILS OF|INITIAL PUBLIC|TYPE\b|THE OFFER|THE ISSUE|Our Company|ISSUE OF|OFFER OF|\())")
    grab("Registered office", r"Registered (?:and Corporate )?Office\s*[:\-]\s*(.{10,200}?)(?=\s(?:Corporate Office|Contact Person|Tel|Telephone|E-?mail|Website))")
    grab("Website", r"Website\s*[:\-]\s*((?:https?://|www\.)\S+)")
    grab("Face value", r"face value of\s*(₹\s*[\d.,]+)")
    grab("Offer", r"((?:INITIAL PUBLIC (?:OFFER|OFFERING|ISSUE)|PUBLIC (?:OFFER|ISSUE)) OF .{20,420}?)(?=\s(?:THE OFFER (?:COMPRISES|INCLUDES)|THE ISSUE (?:COMPRISES|INCLUDES)|THE FACE VALUE|OUR COMPANY, IN CONSULTATION|\(THE “))", re.S)
    fresh = re.search(r"fresh issue[^.]{0,160}?aggregating (?:up ?to )?₹\s*[\d,]+(?:\.\d+)?\s*(?:million|crores?|lakhs?)", flat, re.I) \
        or re.search(r"fresh issue of (?:up ?to )?[\d,]+ equity shares", flat, re.I)
    ofs = re.search(r"offer for sale of (?:up ?to )?[\d,]+ equity shares[^.]{0,120}?(?:aggregating (?:up ?to )?₹\s*[\d,]+(?:\.\d+)?\s*(?:million|crores?|lakhs?))?", flat, re.I) \
        or re.search(r"offer for sale[^.]{0,120}?aggregating (?:up ?to )?₹\s*[\d,]+(?:\.\d+)?\s*(?:million|crores?|lakhs?)", flat, re.I)
    if _money(fresh):
        facts["Fresh issue"] = _money(fresh)[:260]
    if _money(ofs):
        facts["Offer for sale"] = _money(ofs)[:260]
    if "Fresh issue" in facts or "Offer for sale" in facts:
        facts["Structure"] = ("Fresh issue + offer for sale" if "Fresh issue" in facts and "Offer for sale" in facts
                              else "Fresh issue only (money goes to the company)" if "Fresh issue" in facts
                              else "Offer for sale only (money goes to selling shareholders)")
    low = flat.lower()
    banks = [b for b in BANKERS if b.lower() in low]
    if banks:
        facts["Lead managers"] = ", ".join(banks)
    regs = [r for r in REGISTRARS if r.lower() in low]
    if regs:
        facts["Registrar"] = regs[0]
    ex = [e for e, pat in (("NSE", r"\bNSE\b|National Stock Exchange"), ("BSE", r"\bBSE\b")) if re.search(pat, flat)]
    if ex:
        facts["Listing proposed on"] = " and ".join(ex) + (" (SME platform)" if re.search(r"SME Platform|NSE EMERGE|BSE SME", flat, re.I) else "")

    # Find the standard sections through the table of contents, then read just those pages.
    toc, toc_last = [], None
    for i, text in enumerate(pages[:14]):
        entries = re.findall(r"(?m)^(.{3,160}?)\s*\.{4,}\s*(\d{1,4})\s*$", text)
        if len(entries) >= 8:
            toc += [(re.sub(r"\s+", " ", t).strip(" .:–-"), int(n)) for t, n in entries]
            toc_last = i
    sections, risks = {}, []
    if toc:
        # Printed page 1 normally follows the contents; confirm against the RISK FACTORS heading.
        offset = toc_last
        rf = next((n for t, n in toc if re.search(r"RISK FACTORS", t, re.I)), None)
        if rf:
            for cand in range(max(0, toc_last + rf - 4), min(total, toc_last + rf + 14)):
                head = (reader.pages[cand].extract_text() or "")[:260] if cand >= len(pages) else pages[cand][:260]
                if re.search(r"RISK FACTORS", head):
                    offset = cand - rf
                    break

        def read(first, count):
            out = []
            for idx in range(first, min(total, first + count)):
                try:
                    out.append(_clean(reader.pages[idx].extract_text() or "") if idx >= len(pages) else pages[idx])
                except Exception:
                    out.append("")
            return out

        def span(pattern):
            for k, (title, n) in enumerate(toc):
                if re.search(pattern, title, re.I):
                    nxt = next((m for _, m in toc[k + 1:] if m > n), n + 6)
                    return n + offset, max(1, nxt - n)
            return None, 0

        for label, pattern, max_pages, max_chars in WANTED:
            first, length = span(pattern)
            if first is None or first >= total:
                continue
            text = "\n".join(read(first, min(length, max_pages)))
            text = re.sub(r"(?m)^\s*\d{1,4}\s*$\n?", "", text).strip()          # bare page numbers
            if len(text) > 80:
                sections[label] = {"page": first + 1, "text": text[:max_chars] + (" …" if len(text) > max_chars else "")}

        first, length = span(r"RISK FACTORS")
        if first is not None:
            text = "\n".join(read(first, min(length, 30)))
            want = 1
            for m in re.finditer(r"(?m)^\s*(\d{1,2})\.\s+([A-Z][^\n]{25,}(?:\n(?!\s*\d{1,2}\.\s)[^\n]+){0,4})", text):
                if int(m.group(1)) != want:
                    continue
                sentence = re.sub(r"\s+", " ", m.group(2))
                sentence = re.split(r"(?<=[a-z\)])\.\s", sentence)[0]
                risks.append(sentence[:420])
                want += 1
                if want > 15:
                    break
    return {"pages": total, "facts": facts, "sections": sections, "risks": risks, "contents": [t for t, _ in toc][:60],
            "text_found": sum(len(x) for x in pages) > 2000}


async def _download(client: httpx.AsyncClient, doc_id: str, url: str):
    page = await client.get(url)
    page.raise_for_status()
    m = re.search(r"file=(https?://[^'\"&]+\.pdf)", page.text) or re.search(r"['\"=]((?:https?://www\.sebi\.gov\.in)?/sebi_data/attachdocs/[^'\"<> ]+\.pdf)", page.text)
    if not m:
        raise ValueError("No PDF is attached to this SEBI page yet.")
    pdf = m.group(1) if m.group(1).startswith("http") else BASE + m.group(1)
    path = PDF_DIR / f"{doc_id}.pdf"
    if not path.exists():
        size = 0
        async with client.stream("GET", pdf) as r:
            r.raise_for_status()
            with open(path, "wb") as f:
                async for chunk in r.aiter_bytes(1 << 16):
                    size += len(chunk)
                    if size > MAX_PDF:
                        f.close()
                        path.unlink(missing_ok=True)
                        raise ValueError("The document is larger than 120 MB; open it on SEBI's site instead.")
                    f.write(chunk)
    return pdf, path


_analyse_lock = asyncio.Lock()


async def analyse(doc_id: str, client: httpx.AsyncClient | None = None) -> dict:
    row = nse.db.execute("SELECT url, analysis FROM offer_docs WHERE id = ?", (doc_id,)).fetchone()
    if not row:
        raise ValueError("Unknown document")
    if row[1]:
        return json.loads(row[1])
    async with _analyse_lock:
        row = nse.db.execute("SELECT url, analysis FROM offer_docs WHERE id = ?", (doc_id,)).fetchone()
        if row[1]:
            return json.loads(row[1])
        status["analysing"] = doc_id
        own = client is None
        client = client or httpx.AsyncClient(headers=HEADERS, timeout=120, follow_redirects=True)
        try:
            pdf, path = await _download(client, doc_id, row[0])
            result = await asyncio.to_thread(_read_pdf, path)
            result["pdf"] = pdf
            result["size_mb"] = round(path.stat().st_size / 1e6, 1)
            path.unlink(missing_ok=True)          # keep the reading, not the file
        except Exception as exc:
            result = {"error": str(exc) or type(exc).__name__}
        finally:
            status["analysing"] = None
            if own:
                await client.aclose()
        if "error" not in result:
            nse.db.execute("UPDATE offer_docs SET analysis = ?, pdf = ? WHERE id = ?", (json.dumps(result), result["pdf"], doc_id))
            nse.db.commit()
        return result


async def poll_forever() -> None:
    async with httpx.AsyncClient(headers=HEADERS, timeout=60, follow_redirects=True) as client:
        while True:
            try:
                new = await poll_list(client, "DRHP")
                if status["polls"] % 4 == 0:
                    new += await poll_list(client, "RHP")
                    new += await poll_list(client, "FINAL")
                status["last_error"] = None
                if new:
                    for company, doc_type in nse.db.execute(
                            "SELECT company, doc_type FROM offer_docs WHERE backlog = 0 AND first_seen > ?", (time.time() - 120,)).fetchall():
                        for fn in offer_listeners:
                            try:
                                fn(company, doc_type)
                            except Exception:
                                pass
                if new:      # read fresh documents straight away so they are ready when opened
                    for (doc_id,) in nse.db.execute("SELECT id FROM offer_docs WHERE analysis IS NULL AND backlog = 0 ORDER BY first_seen DESC LIMIT 3").fetchall():
                        await analyse(doc_id, client)
            except Exception as exc:
                status["last_error"] = str(exc) or type(exc).__name__
            status["last_poll"] = time.time()
            status["polls"] += 1
            await asyncio.sleep(30)


HISTORY_FROM = "2020-01-01"
AJAX = BASE + "/sebiweb/ajax/home/getnewslistinfo.jsp"
LIST_NAMES = {"DRHP": "Draft Offer Documents filed with SEBI", "RHP": "Red Herring Documents filed with ROC", "FINAL": "Final Offer Documents filed with ROC"}
history = {k: {"page": 0, "oldest": None, "done": False} for k in LISTS}


async def history_forever() -> None:
    """Page back through SEBI's three lists to January 2020, one page every three seconds."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=60, follow_redirects=True) as client:
        for kind in LISTS:
            st = nse.cache_get(f"drhp:hist:{kind}", 3650 * 86400) or {"page": 0, "oldest": None, "done": False}
            history[kind] = st
            failures = 0
            while not st["done"]:
                try:
                    r = await client.post(AJAX, data={
                        "nextValue": "1", "next": "n", "search": "", "fromDate": "", "toDate": "", "fromYear": "", "toYear": "",
                        "deptId": "", "sid": "3", "ssid": "15", "smid": str(LISTS[kind]), "ssidhidden": "15", "intmid": "-1",
                        "sText": "Public Issues", "ssText": LIST_NAMES[kind], "smText": "", "doDirect": str(st["page"])},          # doDirect = 0-based page
                        headers={"Referer": LIST_URL.format(smid=LISTS[kind]), "X-Requested-With": "XMLHttpRequest"})
                    r.raise_for_status()
                    _, oldest = await asyncio.to_thread(_store_rows, r.text, kind, True)
                    failures = 0
                except Exception:
                    failures += 1
                    if failures >= 5:
                        break            # try again on the next start
                    await asyncio.sleep(60)
                    continue
                st["page"] += 1
                st["oldest"] = oldest or st["oldest"]
                st["done"] = not oldest or oldest < HISTORY_FROM or st["page"] > 600
                nse.cache_put(f"drhp:hist:{kind}", st)
                await asyncio.sleep(3)


READ_BACK_DAYS = 180          # documents older than this are read only when you open them
MAIN_DOC = r"(?i)(?<!addendum to )(?<!addendum to the )\b(u?drhp|rhp|red herring|prospectus|offer document)"
_failed: set[str] = set()


async def reader_forever() -> None:
    """Read recent main documents in the background, newest first, so search covers their contents."""
    await asyncio.sleep(90)
    async with httpx.AsyncClient(headers=HEADERS, timeout=120, follow_redirects=True) as client:
        while True:
            cutoff = datetime.fromtimestamp(time.time() - READ_BACK_DAYS * 86400).strftime("%Y-%m-%d")
            todo = [(i, t) for i, t in nse.db.execute(
                "SELECT id, doc_type FROM offer_docs WHERE analysis IS NULL AND date >= ? ORDER BY date DESC LIMIT 60", (cutoff,)).fetchall()
                if i not in _failed and re.search(MAIN_DOC, t or "") and not re.search(r"(?i)addendum|notice|corrigendum|withdraw", t or "")]
            if not todo:
                await asyncio.sleep(600)
                continue
            doc_id = todo[0][0]
            result = await analyse(doc_id, client)
            if "error" in result:
                _failed.add(doc_id)
            await asyncio.sleep(120)


def _snippet(analysis: str | None, terms: list[str]) -> tuple[str, str]:
    """Where in the document the search terms turned up, and the text around them."""
    if not analysis:
        return "", ""
    try:
        a = json.loads(analysis)
    except ValueError:
        return "", ""
    fields = [(k, str(v)) for k, v in (a.get("facts") or {}).items()]
    fields += [("Risk factor", r) for r in a.get("risks") or []]
    fields += [(k, v.get("text", "")) for k, v in (a.get("sections") or {}).items()]
    for label, text in fields:
        low = text.lower()
        hits = [low.find(t) for t in terms if t in low]
        if hits:
            at = min(hits)
            start = max(0, at - 70)
            return label, ("…" if start else "") + re.sub(r"\s+", " ", text[start:at + 170]).strip() + "…"
    return "", ""


def search(q: str, limit: int = 150) -> dict:
    terms = [t.lower() for t in re.findall(r'"([^"]+)"|(\S+)', q) for t in t if t][:8]
    terms = [t.strip() for t in terms if t.strip()]
    if not terms:
        return {"items": [], "total": 0, "terms": [], **status}
    cond = " AND ".join(["lower(company || ' ' || title || ' ' || doc_type || ' ' || coalesce(analysis, '')) LIKE ?"] * len(terms))
    args = [f"%{t}%" for t in terms]
    rows = nse.db.execute(f"SELECT {', '.join(KEYS)}, analysis FROM offer_docs WHERE {cond} ORDER BY date DESC, CAST(id AS INTEGER) DESC LIMIT ?",
                          (*args, limit)).fetchall()
    items = []
    for r in rows:
        it = dict(zip(KEYS, r[:-1]))
        it["analysed"] = r[-1] is not None
        name_hit = all(t in (it["company"] + " " + it["title"]).lower() for t in terms)
        it["where"], it["snippet"] = ("", "") if name_hit else _snippet(r[-1], terms)
        items.append(it)
    return {"items": items, "total": len(items), "terms": terms, **status}


def coverage() -> dict:
    total, read = nse.db.execute("SELECT COUNT(*), SUM(analysis IS NOT NULL) FROM offer_docs").fetchone()
    oldest = nse.db.execute("SELECT MIN(date) FROM offer_docs").fetchone()[0]
    return {"total": total, "read": read or 0, "oldest": oldest, "history": history}


KEYS = ("id", "kind", "title", "company", "doc_type", "date", "url", "pdf", "first_seen", "backlog")


def listing(kind: str | None, limit: int = 100) -> dict:
    sql = f"SELECT {', '.join(KEYS)}, analysis IS NOT NULL FROM offer_docs"
    args = []
    if kind in LISTS:          # anything else, e.g. ALL, lists every kind
        sql += " WHERE kind = ?"
        args.append(kind)
    sql += " ORDER BY date DESC, CAST(id AS INTEGER) DESC LIMIT ?"
    items = [dict(zip(KEYS + ("analysed",), r)) for r in nse.db.execute(sql, (*args, limit))]
    return {"items": items, **status, "coverage": coverage()}


def get(doc_id: str) -> dict | None:
    r = nse.db.execute(f"SELECT {', '.join(KEYS)} FROM offer_docs WHERE id = ?", (doc_id,)).fetchone()
    return dict(zip(KEYS, r)) if r else None
