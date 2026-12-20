"""Exchange filings from NSE's official RSS feeds.

The feeds only carry the newest items, so a background task polls the announcements feed every
15 seconds (the other feeds every minute) and stores everything in SQLite. History builds up from the day the
server first runs, and only while it is running.
"""
import asyncio
import hashlib
import logging
import re
import time
from datetime import datetime

import feedparser
import httpx

from . import nse, universe

log = logging.getLogger("filings")
POLL_SECONDS = 2         # announcements feed; the slower feeds are read every 30th pass (once a minute)
API_SECONDS = 3.0        # a fresh read of NSE's announcements endpoint is started this often
API_IN_FLIGHT = 1        # one request at a time; faster polling (1 s, two in flight) measured no gain
# NSE serves that endpoint from a cache that runs about 27 seconds behind. A request with a
# unique parameter is answered fresh (about 6 seconds behind) but costs NSE's servers real
# work, about 1.2 seconds each. FRESH_READS = True uses those, one every ~3 seconds; set it
# to False to go back to the cached answer if NSE ever objects.
FRESH_READS = True
FEEDS = {
    "ANN": ("Announcement", "Online_announcements"),
    "RES": ("Results", "Financial_Results"),
    "BM": ("Board meeting", "Board_Meetings"),
    "CA": ("Corp action", "Corporate_action"),
    "INS": ("Insider trade", "Insider_Trading"),
    "BSE": ("BSE announcement", None),          # read by bse_forever(), not the NSE feed loop
}

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS filings (
        id TEXT PRIMARY KEY, feed TEXT, company TEXT, symbol TEXT,
        summary TEXT, link TEXT, published TEXT, fetched REAL);
    CREATE INDEX IF NOT EXISTS filings_symbol ON filings (symbol, published);
    CREATE INDEX IF NOT EXISTS filings_published ON filings (published);
    CREATE INDEX IF NOT EXISTS filings_fetched ON filings (fetched);
    CREATE INDEX IF NOT EXISTS filings_link ON filings (link);
    CREATE INDEX IF NOT EXISTS filings_feed_fetched ON filings (feed, fetched);
    """
)
nse.db.commit()

# Full-text index over company, symbol and filing text, kept in step by a trigger.
# Built once (about 20 seconds per 600,000 filings) the first time this version starts.
_fts_new = not nse.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'filings_fts'").fetchone()
nse.db.executescript(
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS filings_fts USING fts5(
        company, symbol, summary, content='filings', content_rowid='rowid',
        tokenize='unicode61 remove_diacritics 2');
    CREATE TRIGGER IF NOT EXISTS filings_fts_ins AFTER INSERT ON filings BEGIN
        INSERT INTO filings_fts(rowid, company, symbol, summary) VALUES (new.rowid, new.company, new.symbol, new.summary);
    END;
    """
)
if _fts_new:
    nse.db.execute("INSERT INTO filings_fts(filings_fts) VALUES ('rebuild')")
nse.db.commit()

status = {"last_poll": None, "last_error": None, "polls": 0, "first_poll": None}
DATE_RE = r"(\d{2}-[A-Za-z]{3}-\d{4})"


def _published(text: str) -> str:
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M"):
        try:
            return datetime.strptime(text.strip(), fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_etag: dict[str, str] = {}
subscribers: set[asyncio.Queue] = set()
listeners: list = []          # callables(symbol, company, summary, published), e.g. phone alerts


def announce(symbol: str | None, company: str, summary: str, published: str, link: str = "", source: str = "NSE") -> None:
    """Hand a newly stored filing to every open browser window."""
    msg = {"symbol": symbol, "company": company, "summary": summary[:200], "published": published, "seen": time.time()}
    for q in list(subscribers):
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass
    for fn in listeners:
        try:
            fn(symbol, company, summary, published, link, source)
        except Exception:
            pass


class Refused(Exception):
    """NSE declined the request; slow right down rather than push."""


def _has(symbol: str | None, published: str, from_api: bool) -> bool:
    """Is this filing already stored from the other source (feed vs endpoint)?"""
    if not symbol:
        return False
    op = "=" if from_api else "!="
    return bool(nse.db.execute(
        f"SELECT 1 FROM filings WHERE symbol = ? AND published = ? AND substr(id, 1, 1) {op} 'N' LIMIT 1",
        (symbol, published)).fetchone())


async def poll_once(client: httpx.AsyncClient, codes=None) -> None:
    fresh = []
    for code, (_label, name) in FEEDS.items():
        if not name or (codes and code not in codes):
            continue
        # Ask only "has it changed?"; an unchanged feed costs NSE and us almost nothing.
        r = await client.get(f"{universe.BASE}/RSS/{name}.xml", headers={"If-None-Match": _etag[code]} if code in _etag else {})
        if r.status_code == 304:
            continue
        if r.status_code in (403, 429):
            raise Refused(f"NSE answered {r.status_code} to the {name} feed")
        r.raise_for_status()
        if r.headers.get("etag"):
            _etag[code] = r.headers["etag"]
        # Parsing and storing a few hundred entries takes most of a second: do it off the event loop.
        fresh += await asyncio.to_thread(_store_feed, code, r.content, bool(status["first_poll"]))
    for item in fresh:
        announce(*item)


def _store_feed(code: str, content: bytes, live: bool) -> list:
    fresh = []
    if True:
        for e in feedparser.parse(content).entries:
            title = (e.get("title") or "").strip()
            company = title.split(" - Ex-Date")[0].strip()
            summary = (e.get("summary") or "").strip()
            if " - Ex-Date" in title:
                summary = title.split(" - ", 1)[1] + " | " + summary
            link = e.get("link") or ""
            pub = e.get("published") or ""
            symbol, published = universe.symbol_for_name(company), _published(pub)
            if code == "ANN" and _has(symbol, published, from_api=True):
                continue
            if code == "ANN" and link.lower().endswith(".pdf") and nse.db.execute(
                    "SELECT 1 FROM filings WHERE link = ? LIMIT 1", (link,)).fetchone():
                continue                     # the same document, already stored from NSE's announcement list
            fid = hashlib.sha1(f"{code}|{title}|{pub}|{link}|{summary}".encode()).hexdigest()
            cur = nse.db.execute(
                "INSERT OR IGNORE INTO filings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (fid, code, company, symbol, summary, link, published, time.time()))
            if cur.rowcount and live:
                fresh.append((symbol, company, summary, published, link, "NSE"))
    nse.db.commit()
    return fresh


def store_api_rows(rows: list, live: bool, defer: bool = False):
    """Store announcements from NSE's endpoint. History rows keep their own time as 'fetched'."""
    added, now, fresh = 0, time.time(), []
    for x in rows:
        symbol, published = (x.get("symbol") or "").strip(), (x.get("sort_date") or "").strip()
        if not symbol or len(published) != 19 or not x.get("seq_id"):
            continue
        if live and _has(symbol, published, from_api=False):
            continue
        try:
            when = now if live else datetime.strptime(published, "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        if x.get("sm_name"):
            universe._by_name.setdefault(universe.norm(x["sm_name"]), symbol)
        text = " ".join((x.get("attchmntText") or "").split())
        cur = nse.db.execute(
            "INSERT OR IGNORE INTO filings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"N{x['seq_id']}", "ANN", (x.get("sm_name") or symbol).strip(), symbol,
             f"{(x.get('desc') or 'Announcement').strip()} | {text}"[:900], x.get("attchmntFile") or "", published, when))
        added += cur.rowcount
        if live and cur.rowcount:
            fresh.append((symbol, (x.get("sm_name") or symbol).strip(), f"{(x.get('desc') or '').strip()} | {text}", published, x.get("attchmntFile") or "", "NSE"))
    nse.db.commit()
    if defer:                       # called from a worker thread: the caller announces on the event loop
        return added, fresh
    for item in fresh:
        announce(*item)
    return added


async def poll_forever() -> None:
    async with httpx.AsyncClient(headers=universe.HEADERS, timeout=25, follow_redirects=True) as client:
        while True:
            wait = POLL_SECONDS
            try:
                await poll_once(client, None if status["polls"] % 30 == 0 else ("ANN",))
                status["last_error"] = None
            except Refused as exc:
                status["last_error"] = f"{exc}; pausing 5 minutes"
                wait = 300
            except Exception as exc:
                status["last_error"] = str(exc) or type(exc).__name__
                wait = 10
            status["last_poll"] = time.time()
            status["first_poll"] = status["first_poll"] or status["last_poll"]
            status["polls"] += 1
            await asyncio.sleep(wait)


async def api_forever() -> None:
    """Read the newest announcements from NSE's endpoint, starting a fresh request every second.

    Each fresh (uncached) request takes about 1.2 s, so requests overlap, at most two at a time.
    If NSE refuses, everything pauses for 15 minutes and then continues with cached reads only.
    """
    from .backfill import API, HEADERS
    await asyncio.sleep(8)        # let the feed's first pass store its backlog first
    slots = asyncio.Semaphore(API_IN_FLIGHT)
    state = {"pause_until": 0.0, "n": 0}

    async def one(client: httpx.AsyncClient, index: str) -> None:
        try:
            params = {"index": index}
            if FRESH_READS and not status.get("fresh_refused"):
                params["_"] = str(int(time.time() * 1000))
            r = await client.get(API, params=params)
            if r.status_code in (401, 403, 429):
                status["api_state"] = f"refused ({r.status_code}); pausing 15 minutes, then cached reads only"
                status["fresh_refused"] = True
                state["pause_until"] = time.time() + 900
                return
            r.raise_for_status()
            data = r.json()
            added, fresh = await asyncio.to_thread(store_api_rows, data if isinstance(data, list) else [], True, True)
            for item in fresh:
                announce(*item)
            status["api_new"] = status.get("api_new", 0) + added
            status["api_state"] = "live"
            status["api_ok_at"] = time.time()
            status["api_requests"] = status.get("api_requests", 0) + 1
        except Exception as exc:
            status["api_state"] = f"{type(exc).__name__}"
            state["pause_until"] = max(state["pause_until"], time.time() + 10)
        finally:
            slots.release()

    async with httpx.AsyncClient(headers=HEADERS, timeout=25, follow_redirects=True,
                                 limits=httpx.Limits(max_connections=4, max_keepalive_connections=4)) as client:
        while True:
            if time.time() < state["pause_until"]:
                await asyncio.sleep(1)
                continue
            # main board on every tick; the SME board (far fewer filings) on every fifth
            index = "sme" if state["n"] % 5 == 4 else "equities"
            state["n"] += 1
            await slots.acquire()               # never more than two requests in flight
            asyncio.create_task(one(client, index))
            await asyncio.sleep(API_SECONDS)


# ---- BSE: its public announcements feed (refreshed by BSE about once a minute)
BSE_FEED = "https://www.bseindia.com/data/xml/announcements.xml"
BSE_SECONDS = 15
_bse_seen: set[str] = set()


def _store_bse(content: bytes) -> list:
    fresh, first = [], not _bse_seen
    for e in feedparser.parse(content).entries:
        link = e.get("link") or ""
        if not link or link in _bse_seen:
            continue
        _bse_seen.add(link)
        title = (e.get("title") or "").strip()
        m = re.match(r"^(.*?)\s*\((\d{6})\)\s*$", title)
        company = (m.group(1) if m else title).strip()
        summary = re.sub(r"\s+", " ", (e.get("summary") or "")).strip()
        published = _published(e.get("published") or "")
        symbol = universe.symbol_for_name(company)
        if symbol:
            # Skip it if NSE already gave us this company's filing within ten minutes either side.
            pub_ts = datetime.strptime(published, "%Y-%m-%d %H:%M:%S").timestamp()
            near = nse.db.execute(
                "SELECT 1 FROM filings WHERE symbol = ? AND feed = 'ANN' AND published BETWEEN ? AND ? LIMIT 1",
                (symbol, datetime.fromtimestamp(pub_ts - 600).strftime("%Y-%m-%d %H:%M:%S"),
                 datetime.fromtimestamp(pub_ts + 600).strftime("%Y-%m-%d %H:%M:%S"))).fetchone()
            if near:
                continue
        fid = "B" + hashlib.sha1(link.encode()).hexdigest()
        cur = nse.db.execute("INSERT OR IGNORE INTO filings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (fid, "BSE", company, symbol, f"BSE {m.group(2) if m else ''} | {summary}", link, published, time.time()))
        if cur.rowcount and not first:
            fresh.append((symbol, company, summary, published, link, "BSE"))
    nse.db.commit()
    return fresh


async def bse_forever() -> None:
    await asyncio.sleep(15)
    async with httpx.AsyncClient(headers=universe.HEADERS, timeout=40, follow_redirects=True) as client:
        while True:
            wait = BSE_SECONDS
            try:
                r = await client.get(BSE_FEED)
                if r.status_code in (403, 429):
                    status["bse_state"] = f"refused ({r.status_code}); pausing 30 minutes"
                    wait = 1800
                else:
                    r.raise_for_status()
                    for item in await asyncio.to_thread(_store_bse, r.content):
                        announce(*item)
                    status["bse_state"] = "live"
                    status["bse_ok_at"] = time.time()
            except Exception as exc:
                status["bse_state"] = type(exc).__name__
                wait = 60
            await asyncio.sleep(wait)


KEYS = ("feed", "company", "symbol", "summary", "link", "published", "fetched")


def _lag(row: dict, first_fetch: float) -> float | None:
    """Seconds between NSE's timestamp and when the terminal saw the item.

    Only meaningful for items that arrived after this run's first poll: the first
    poll after a start picks up a backlog published while the server was off.
    """
    if not first_fetch or row["fetched"] - first_fetch < 30:
        return None
    try:
        pub = datetime.strptime(row["published"], "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None
    return round(row["fetched"] - pub, 1)


def _one_each(items: list[dict]) -> list[dict]:
    """NSE sometimes posts the same PDF under two or more announcement numbers a few seconds apart: list it once."""
    seen, out = set(), []
    for it in items:
        link = it.get("link") or ""
        key = (link, (it.get("summary") or "")[:60]) if link.lower().endswith(".pdf") else None
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(it)
    return out


def query(symbols: list[str] | None, feed: str | None, limit: int, offset: int = 0) -> dict:
    where, args = [], []
    if symbols is not None:
        if not symbols:
            return {"items": [], **_meta()}
        where.append(f"symbol IN ({','.join('?' * len(symbols))})")
        args += [s.upper() for s in symbols]
    if feed and feed.upper() in FEEDS:
        where.append("feed = ?")
        args.append(feed.upper())
    sql = f"SELECT {', '.join(KEYS)} FROM filings"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY published DESC LIMIT ? OFFSET ?"
    meta = _meta()
    items = _one_each([dict(zip(KEYS, r)) for r in nse.db.execute(sql, (*args, limit, offset)).fetchall()])
    for it in items:
        it["lag_sec"] = _lag(it, status["first_poll"])
    out = {"items": items, **meta}
    if symbols and len(symbols) == 1:
        out["symbol_total"] = nse.db.execute("SELECT COUNT(*) FROM filings WHERE symbol = ?", (symbols[0].upper(),)).fetchone()[0]
    return out


def parse_search(text: str) -> dict:
    """'sym:SBIN from:2024-01-01 to:2024-12-31 "preferential issue" buyback' -> filters + FTS query."""
    filters, terms = {}, []
    for m in re.finditer(r'(\w+):("[^"]*"|\S+)|"([^"]+)"|(\S+)', text or ""):
        key, val, phrase, word = m.groups()
        if key and key.lower() in ("sym", "symbol", "from", "to", "type"):
            filters[key.lower()[:4] if key.lower() != "symbol" else "sym"] = val.strip('"')
        elif phrase:
            terms.append('"' + phrase.replace('"', "") + '"')
        else:
            w = re.sub(r"[^\w&.-]", "", word or (key + ":" + val if key else ""))
            if w:
                terms.append('"' + w + '"*')
    return {"filters": filters, "match": " ".join(terms), "terms": [t.strip('"*') for t in terms]}


def search(text: str, limit: int = 200, offset: int = 0) -> dict:
    q = parse_search(text)
    f = q["filters"]
    where, args = [], []
    if q["match"]:
        where.append("filings.rowid IN (SELECT rowid FROM filings_fts WHERE filings_fts MATCH ?)")
        args.append(q["match"])
    if f.get("sym"):
        where.append("filings.symbol = ?")
        args.append(f["sym"].upper())
    if f.get("from"):
        where.append("filings.published >= ?")
        args.append(f["from"])
    if f.get("to"):
        where.append("filings.published <= ?")
        args.append(f["to"] + " 23:59:59")
    if f.get("type"):
        where.append("filings.summary LIKE ?")
        args.append(f["type"] + "%")
    if not where:
        return {"items": [], "total": 0, "query": q, "error": "Type something to search for."}
    cond = " AND ".join(where)
    try:
        total = nse.db.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM filings WHERE {cond} LIMIT 20000)", args).fetchone()[0]
        rows = nse.db.execute(f"SELECT {', '.join(KEYS)} FROM filings WHERE {cond} ORDER BY published DESC LIMIT ? OFFSET ?",
                              (*args, limit, offset)).fetchall()
    except Exception as exc:
        return {"items": [], "total": 0, "query": q, "error": f"Could not run that search: {exc}"}
    return {"items": _one_each([dict(zip(KEYS, r)) for r in rows]), "total": total, "capped": total >= 20000, "query": q,
            "feeds": {k: v[0] for k, v in FEEDS.items()}, "oldest": _count["oldest"]}


_count = {"at": 0.0, "total": 0, "since": None, "oldest": None}


def _meta() -> dict:
    if time.time() - _count["at"] > 300:          # a full count of 700,000+ rows is not free
        total, since = nse.db.execute("SELECT COUNT(*), MIN(fetched) FROM filings").fetchone()
        oldest = nse.db.execute("SELECT MIN(published) FROM filings").fetchone()[0]
        _count.update(at=time.time(), total=total, since=since, oldest=oldest)
    total, since = _count["total"], _count["since"]
    lags = []
    if status["first_poll"]:
        for pub, fetched in nse.db.execute(
                "SELECT published, fetched FROM filings WHERE fetched > ? AND substr(id, 1, 1) = 'N' "
                "ORDER BY fetched DESC LIMIT 200", (max(status["first_poll"] + 30, time.time() - 6 * 3600),)):
            try:
                lag = (fetched - datetime.strptime(pub, "%Y-%m-%d %H:%M:%S").timestamp()) / 60
            except ValueError:
                continue
            if 0 <= lag < 240:
                lags.append(lag)
    lags.sort()
    return {
        "stored": total, "collecting_since": since, "oldest": _count["oldest"],
        "median_lag_min": round(lags[len(lags) // 2], 1) if lags else None, "lag_samples": len(lags),
        "median_lag_sec": round(lags[len(lags) // 2] * 60) if lags else None,
        "fastest_lag_sec": round(lags[0] * 60) if lags else None,
        "feeds": {k: v[0] for k, v in FEEDS.items()}, **status,
    }


def events(days_back: int = 60) -> list[dict]:
    """Upcoming board meetings and ex-dates parsed from stored filings."""
    today = datetime.now().strftime("%Y-%m-%d")
    out, seen = [], set()
    cutoff = time.time() - days_back * 86400
    for feed, company, symbol, summary, link in nse.db.execute(
            "SELECT feed, company, symbol, summary, link FROM filings "
            "WHERE feed IN ('BM', 'CA') AND fetched > ?", (cutoff,)):
        if feed == "BM":
            m = re.search(r"(?:Meeting Date:|held on)\s*" + DATE_RE, summary)
            what = re.sub(r"\s*\|?\s*Meeting Date:.*$", "", summary)
            what = re.sub(r"^.*?has informed the Exchange about\s*", "", what)
            kind = "Results" if re.search(r"financial results|results for", summary, re.I) else "Board meeting"
        else:
            m = re.search(r"Ex-Date:\s*" + DATE_RE, summary)
            p = re.search(r"PURPOSE:([^|]+)", summary)
            what, kind = (p.group(1).strip().title() if p else summary), "Ex-date"
        if not m:
            continue
        try:
            when = datetime.strptime(m.group(1), "%d-%b-%Y").strftime("%Y-%m-%d")
        except ValueError:
            continue
        key = (when, company, kind)
        if when < today or key in seen:
            continue
        seen.add(key)
        out.append({"date": when, "company": company, "symbol": symbol, "kind": kind,
                    "what": what[:220], "link": link})
    out.sort(key=lambda e: (e["date"], e["company"]))
    return out
