"""Client for the NSE Bhavcopy MCP server, with a SQLite response cache.

The server publishes end-of-day data, so responses are cached for a few
minutes to keep the terminal snappy and the load on NSE low.
"""
import asyncio
import json
import logging
import math
import sqlite3
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

URL = "https://mcp.nseindia.in/bhavcopy/cm/mcp"
CACHE_TTL = 15 * 60
CALL_TIMEOUT = 45

TOOLS = {
    "get_top_by_volume", "get_top_movers", "nse_lookup_symbol", "get_market_mood",
    "get_index_valuation", "get_market_breadth", "get_corporate_actions",
    "compare_indices", "get_index_movers", "get_ltp_by_date", "get_bulk_quote",
    "get_volume_analysis", "get_stock_history", "get_index_snapshot",
    "search_symbols", "get_stock_vs_index", "compare_stocks", "get_index_history",
    "moving_average", "get_52_week_high_low", "get_index_performance",
}

# The server answers 501 to session-termination requests; the client logs it as a warning.
logging.getLogger("mcp").setLevel(logging.ERROR)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)
SLOW: list = []          # (held_ms, waited_ms, thread, sql) for slow statements; read by /api/debug


def _note(sql, waited, held):
    if held > 0.05 or waited > 0.25:
        SLOW.append((round(held * 1000), round(waited * 1000), threading.current_thread().name[:12], " ".join(sql.split())[:110]))
        del SLOW[:-200]


class _Result:
    """A fully read query result, so no cursor is shared between threads."""

    def __init__(self, rows, rowcount, lastrowid):
        self._rows, self.rowcount, self.lastrowid = rows, rowcount, lastrowid

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class _LockedDB:
    """One SQLite connection shared by the event loop and FastAPI's worker threads.

    Every call runs under a lock and returns its rows already fetched; without this,
    concurrent requests interleave on the same connection and corrupt each other's results.
    """

    def __init__(self, path):
        self._path = str(path)
        self._tls = threading.local()
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA wal_autocheckpoint=20000")      # checkpoints run from a background thread instead
            self._conn.execute("PRAGMA cache_size=-65536")             # 64 MB page cache
        threading.Thread(target=self._checkpoints, daemon=True, name="db-checkpoint").start()

    def _checkpoints(self):
        """Fold the write-ahead log back into the database every minute, off the main loop."""
        while True:
            time.sleep(60)
            try:
                with self._lock:
                    self._conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except Exception:
                pass

    _READS = ("SELECT", "WITH")

    def _reader(self):
        """This thread's own read connection. SQLite in WAL mode lets readers run alongside the writer, so a long
        search in a background job no longer holds up every other request waiting on the shared lock."""
        conn = getattr(self._tls, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, check_same_thread=False, timeout=30)
            conn.execute("PRAGMA query_only=1")
            conn.execute("PRAGMA cache_size=-16384")
            self._tls.conn = conn
        return conn

    def execute(self, sql, args=()):
        t0 = time.perf_counter()
        head = sql.lstrip()[:6].upper()
        if head.startswith(self._READS) and not getattr(self._tls, "dirty", False):
            # a read, from a thread with no uncommitted writes of its own: no shared lock needed
            cur = self._reader().execute(sql, args)
            res = _Result(cur.fetchall(), cur.rowcount, cur.lastrowid)
            _note(sql, 0.0, time.perf_counter() - t0)
            return res
        if not head.startswith(self._READS):
            self._tls.dirty = True
        with self._lock:
            t1 = time.perf_counter()
            cur = self._conn.execute(sql, args)
            res = _Result(cur.fetchall() if cur.description else [], cur.rowcount, cur.lastrowid)
            t2 = time.perf_counter()
        _note(sql, t1 - t0, t2 - t1)
        return res

    def executemany(self, sql, seq):
        self._tls.dirty = True
        with self._lock:
            cur = self._conn.executemany(sql, seq)
            return _Result([], cur.rowcount, cur.lastrowid)

    def executescript(self, script):
        with self._lock:
            self._conn.executescript(script)

    def commit(self):
        t0 = time.perf_counter()
        with self._lock:
            t1 = time.perf_counter()
            self._conn.commit()
            t2 = time.perf_counter()
        self._tls.dirty = False
        _note("COMMIT", t1 - t0, t2 - t1)


db = _LockedDB(DATA_DIR / "terminal.db")
db.executescript(
    """
    CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, ts REAL, body TEXT);
    CREATE TABLE IF NOT EXISTS watchlist (symbol TEXT PRIMARY KEY, pos INTEGER);
    CREATE TABLE IF NOT EXISTS notes (symbol TEXT PRIMARY KEY, body TEXT, updated REAL);
    """
)
db.commit()

def cache_get(key: str, ttl: float):
    """Return a cached JSON value, or None if missing or older than ttl seconds."""
    row = db.execute("SELECT ts, body FROM cache WHERE key = ?", (key,)).fetchone()
    if row and time.time() - row[0] < ttl:
        return json.loads(row[1])
    return None


def cache_put(key: str, value) -> None:
    db.execute("REPLACE INTO cache VALUES (?, ?, ?)", (key, time.time(), json.dumps(value)))
    db.commit()


_sem = asyncio.Semaphore(4)
_inflight: dict[str, asyncio.Task] = {}


class NseError(Exception):
    pass


async def _raw_call(tool: str, args: dict) -> str:
    async with streamable_http_client(URL) as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            res = await session.call_tool(tool, args)
            text = "".join(getattr(c, "text", "") or "" for c in res.content)
            if getattr(res, "is_error", False):
                raise NseError(text or f"{tool} failed")
            return text


def _leaf(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


async def _fetch(tool: str, args: dict, key: str):
    async with _sem:
        try:
            text = await asyncio.wait_for(_raw_call(tool, args), CALL_TIMEOUT)
        except NseError:
            raise
        except asyncio.TimeoutError:
            raise NseError(f"NSE server timed out on {tool}") from None
        except Exception as exc:  # network errors arrive wrapped in exception groups
            leaf = _leaf(exc)
            if isinstance(leaf, NseError):
                raise leaf from None
            raise NseError(f"NSE server unreachable: {leaf}") from None
    try:
        data = json.loads(text)
    except ValueError:
        data = {"text": text}
    if not (isinstance(data, dict) and "error" in data):
        db.execute("REPLACE INTO cache VALUES (?, ?, ?)", (key, time.time(), json.dumps(data)))
        db.commit()
    return data


async def call(tool: str, args: dict):
    """Call an NSE MCP tool, returning parsed JSON (cached for CACHE_TTL)."""
    if tool not in TOOLS:
        raise NseError(f"Unknown tool {tool}")
    key = tool + ":" + json.dumps(args, sort_keys=True)
    row = db.execute("SELECT ts, body FROM cache WHERE key = ?", (key,)).fetchone()
    if row and time.time() - row[0] < CACHE_TTL:
        return json.loads(row[1])
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(_fetch(tool, args, key))
        _inflight[key] = task
        task.add_done_callback(lambda _t: _inflight.pop(key, None))
        task.add_done_callback(lambda t: t.cancelled() or t.exception())      # a background refresh may fail quietly
    if row and time.time() - row[0] < 2 * 86400:
        return json.loads(row[1])          # older copy now; the fresh one replaces it in the cache
    return await asyncio.shield(task)


def _chunk_ends(months: int) -> list[str]:
    """End dates for overlapping 3-month chunks covering `months` back from today."""
    n = max(1, math.ceil(months * 30.5 / 85))
    today = date.today()
    return ["today"] + [(today - timedelta(days=85 * i)).isoformat() for i in range(1, n)]


async def stock_history(symbol: str, months: int, adjusted: bool = True) -> dict:
    """Daily bars for a stock, optionally back-adjusted for splits and bonuses."""
    chunks = await asyncio.gather(*[
        call("get_stock_history", {"symbol": symbol, "months": 3, "endDate": end})
        for end in _chunk_ends(months)
    ])
    first = chunks[0]
    if isinstance(first, dict) and not first.get("data"):
        raise NseError(first.get("error") or f"No price history for {symbol}")
    rows: dict[str, dict] = {}
    for chunk in chunks:
        for r in (chunk.get("data") or []) if isinstance(chunk, dict) else []:
            if r["date"] not in rows or r.get("series") == "EQ":
                rows[r["date"]] = r
    cutoff = (date.today() - timedelta(days=int(months * 30.5) + 1)).isoformat()
    dates = sorted(d for d in rows if d >= cutoff)
    bars = [{
        "time": d, "open": rows[d]["open"], "high": rows[d]["high"],
        "low": rows[d]["low"], "close": rows[d]["close"], "volume": rows[d]["volume"],
    } for d in dates]

    actions = []
    if bars:
        ca = await call("get_corporate_actions", {
            "symbol": symbol, "fromDate": bars[0]["time"], "toDate": date.today().isoformat(),
        })
        actions = ca.get("actions") or [] if isinstance(ca, dict) else []
    if adjusted:
        for a in actions:
            f = a.get("adjustmentFactor") or 1.0
            if f == 1.0 or not a.get("exDate"):
                continue
            for b in bars:
                if b["time"] < a["exDate"]:
                    for k in ("open", "high", "low", "close"):
                        b[k] = round(b[k] * f, 2)
                    b["volume"] = round(b["volume"] / f)
    return {"symbol": symbol, "adjusted": adjusted, "bars": bars, "actions": actions}


async def index_history(name: str, months: int) -> dict:
    chunks = await asyncio.gather(*[
        call("get_index_history", {"indexName": name, "months": 3, "endDate": end})
        for end in _chunk_ends(months)
    ])
    first = chunks[0]
    if isinstance(first, dict) and not first.get("data"):
        raise NseError(first.get("error") or f"No history for index {name}")
    rows: dict[str, dict] = {}
    for chunk in chunks:
        for r in (chunk.get("data") or []) if isinstance(chunk, dict) else []:
            rows[r["date"]] = r
    cutoff = (date.today() - timedelta(days=int(months * 30.5) + 1)).isoformat()
    bars = [{
        "time": d, "open": rows[d]["open"], "high": rows[d]["high"], "low": rows[d]["low"],
        "close": rows[d]["close"], "volume": rows[d].get("volume") or 0,
        "pe": rows[d].get("pe"), "pb": rows[d].get("pb"),
    } for d in sorted(rows) if d >= cutoff]
    return {"index": first.get("index", name), "bars": bars}
