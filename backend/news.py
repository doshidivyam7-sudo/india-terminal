"""The news wire: headlines from publishers', broadcasters' and government feeds.

A background task polls every source every two minutes and stores headlines in
SQLite (headline, source, time and link only — the story stays on the
publisher's site). Sources without a working feed of their own are read through
Google News' RSS search restricted to that site. Each headline is tagged with
the Nifty 500 companies it names, so the wire can be filtered to a watchlist.

Posts from X arrive separately, through xfeed.py and the official X API.
"""
import asyncio
import calendar
import hashlib
import logging
import re
import time
from urllib.parse import quote_plus

import feedparser
import httpx

from . import nse, universe

log = logging.getLogger("news")
POLL_SECONDS = 120
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) personal-research-terminal",
           "Accept": "application/rss+xml,application/xml,text/xml,*/*"}


def gnews(query: str, hindi: bool = False) -> str:
    lang = ("hi", "hi") if hindi else ("en-IN", "en")
    return f"https://news.google.com/rss/search?q={quote_plus(query)}+when:1d&hl={lang[0]}&gl=IN&ceid=IN:{lang[1]}"


# (source, category, url). A source of "*" means "use the publisher Google News names".
# Categories: MKT markets, CO companies, BRK results & broker calls, DEAL IPOs/deals/orders,
# ECO economy & policy, GOV government & regulators, COM commodities & FX, GLB global,
# STUP startups & private markets, HIN Hindi. (X posts are added by xfeed.py.)
ET = "https://economictimes.indiatimes.com"
CNBC18 = "https://www.cnbctv18.com/commonfeeds/v1/cne/rss"
FEEDS = [
    # markets
    ("NDTV Profit", "MKT", "https://feeds.feedburner.com/ndtvprofit-latest"),
    ("CNBC-TV18", "MKT", f"{CNBC18}/market.xml"),
    ("CNBC-TV18", "MKT", f"{CNBC18}/latest.xml"),
    ("ET Markets", "MKT", f"{ET}/markets/rssfeeds/1977021501.cms"),
    ("ET Markets", "MKT", f"{ET}/markets/stocks/rssfeeds/2146842.cms"),
    ("Mint", "MKT", "https://www.livemint.com/rss/markets"),
    ("Mint", "MKT", "https://www.livemint.com/rss/money"),
    ("BusinessLine", "MKT", "https://www.thehindubusinessline.com/markets/feeder/default.rss"),
    ("Business Standard", "MKT", "https://www.business-standard.com/rss/markets-106.rss"),
    ("Business Standard", "MKT", "https://www.business-standard.com/rss/finance-103.rss"),
    ("Moneycontrol", "MKT", gnews("site:moneycontrol.com")),
    ("Zee Business", "MKT", gnews("site:zeebiz.com")),
    ("Financial Express", "MKT", gnews("site:financialexpress.com market")),
    ("Business Today", "MKT", gnews("site:businesstoday.in")),
    ("Google News", "MKT", "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-IN&gl=IN&ceid=IN:en"),
    ("*", "MKT", gnews("FII DII flows India equities")),
    # companies
    ("Economic Times", "CO", f"{ET}/industry/rssfeeds/13352306.cms"),
    ("Economic Times", "CO", f"{ET}/industry/banking/finance/rssfeeds/13358259.cms"),
    ("Mint", "CO", "https://www.livemint.com/rss/companies"),
    ("Mint", "CO", "https://www.livemint.com/rss/industry"),
    ("BusinessLine", "CO", "https://www.thehindubusinessline.com/companies/feeder/default.rss"),
    ("Business Standard", "CO", "https://www.business-standard.com/rss/companies-101.rss"),
    ("CNBC-TV18", "CO", f"{CNBC18}/business.xml"),
    ("Fortune India", "CO", gnews("site:fortuneindia.com")),
    # results and broker calls
    ("CNBC-TV18", "BRK", f"{CNBC18}/earnings.xml"),
    ("Economic Times", "BRK", f"{ET}/markets/stocks/earnings/rssfeeds/2143429.cms"),
    ("*", "BRK", gnews('"Q2 results" OR "quarterly results" net profit crore')),
    ("*", "BRK", gnews('"target price" brokerage India stock')),
    ("*", "BRK", gnews("CRISIL OR ICRA OR CARE Ratings upgrade OR downgrade")),
    # IPOs, deals, orders
    ("Economic Times", "DEAL", f"{ET}/markets/ipos/fpos/rssfeeds/14655708.cms"),
    ("*", "DEAL", gnews("IPO GMP OR IPO subscription OR IPO listing India")),
    ("*", "DEAL", gnews('"block deal" OR "bulk deal" NSE OR BSE')),
    ("*", "DEAL", gnews('"bags order" OR "wins order" OR "order worth" crore')),
    ("*", "DEAL", gnews("acquisition OR stake sale OR merger India crore company")),
    # economy and policy
    ("CNBC-TV18", "ECO", f"{CNBC18}/economy.xml"),
    ("Economic Times", "ECO", f"{ET}/news/economy/rssfeeds/1373380680.cms"),
    ("Mint", "ECO", "https://www.livemint.com/rss/economy"),
    ("BusinessLine", "ECO", "https://www.thehindubusinessline.com/economy/feeder/default.rss"),
    ("Business Standard", "ECO", "https://www.business-standard.com/rss/economy-102.rss"),
    ("The Hindu", "ECO", "https://www.thehindu.com/business/feeder/default.rss"),
    ("Indian Express", "ECO", "https://indianexpress.com/section/business/feed/"),
    ("Times of India", "ECO", "https://timesofindia.indiatimes.com/rssfeeds/1898055.cms"),
    # government and regulators
    ("PIB", "GOV", gnews("site:pib.gov.in")),
    ("RBI", "GOV", "https://www.rbi.org.in/pressreleases_rss.xml"),
    ("RBI", "GOV", "https://www.rbi.org.in/notifications_rss.xml"),
    ("SEBI", "GOV", "https://www.sebi.gov.in/sebirss.xml"),
    ("NSE circulars", "GOV", "https://nsearchives.nseindia.com/content/RSS/Circulars.xml"),
    ("*", "GOV", gnews("IRDAI circular OR IRDAI insurance regulator")),
    # commodities and currency
    ("Economic Times", "COM", f"{ET}/markets/commodities/rssfeeds/1808152121.cms"),
    ("Economic Times", "COM", f"{ET}/markets/forex/rssfeeds/1150221130.cms"),
    ("*", "COM", gnews("rupee dollar OR bond yield India RBI")),
    ("*", "COM", gnews("crude oil OR gold price OR MCX India")),
    # global
    ("Reuters", "GLB", gnews("site:reuters.com india")),
    ("Bloomberg", "GLB", gnews("site:bloomberg.com india")),
    ("CNBC", "GLB", "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    ("CNBC", "GLB", "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
    ("CNBC", "GLB", "https://www.cnbc.com/id/19832390/device/rss/rss.html"),
    ("MarketWatch", "GLB", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("Financial Times", "GLB", "https://www.ft.com/rss/home"),
    ("Nikkei Asia", "GLB", "https://asia.nikkei.com/rss/feed/nar"),
    ("US Federal Reserve", "GLB", "https://www.federalreserve.gov/feeds/press_all.xml"),
    # startups and private markets
    ("Inc42", "STUP", "https://inc42.com/feed/"),
    ("YourStory", "STUP", "https://yourstory.com/feed"),
    ("VCCircle", "STUP", gnews("site:vccircle.com")),
    # Hindi
    ("CNBC Awaaz", "HIN", gnews("site:hindi.cnbctv18.com", hindi=True)),
    ("Aaj Tak", "HIN", gnews("site:aajtak.in business", hindi=True)),
    ("Zee Business Hindi", "HIN", gnews("site:zeebiz.com/hindi", hindi=True)),
    ("Moneycontrol Hindi", "HIN", gnews("site:hindi.moneycontrol.com", hindi=True)),
    ("ET Hindi", "HIN", gnews("site:hindi.economictimes.com", hindi=True)),
    ("Dainik Bhaskar", "HIN", gnews("site:bhaskar.com business", hindi=True)),
]
CATEGORIES = {"MKT": "Markets", "CO": "Companies", "BRK": "Results & broker calls", "DEAL": "IPOs, deals & orders",
              "ECO": "Economy & policy", "GOV": "Govt & regulators", "COM": "Commodities & FX", "GLB": "Global",
              "STUP": "Startups", "HIN": "Hindi", "SOC": "Telegram & social", "X": "X posts"}

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS news (
        id TEXT PRIMARY KEY, source TEXT, cat TEXT, title TEXT, link TEXT,
        ts REAL, fetched REAL, tags TEXT);
    CREATE INDEX IF NOT EXISTS news_cat_ts ON news (cat, ts);
    CREATE INDEX IF NOT EXISTS news_ts ON news (ts);
    """
)
nse.db.commit()
status = {"last_poll": None, "sources_ok": 0, "sources_total": len(FEEDS), "polls": 0}

# ---- tagging headlines with the companies they name -------------------------
ALIASES = {
    "RELIANCE": ["Reliance Industries", "RIL"], "HDFCBANK": ["HDFC Bank"], "ICICIBANK": ["ICICI Bank"],
    "SBIN": ["SBI", "State Bank of India"], "INFY": ["Infosys"], "TCS": ["TCS", "Tata Consultancy"],
    "LT": ["L&T", "Larsen & Toubro", "Larsen and Toubro"], "ITC": ["ITC"], "BHARTIARTL": ["Airtel"],
    "KOTAKBANK": ["Kotak Mahindra Bank", "Kotak Bank"], "AXISBANK": ["Axis Bank"], "M&M": ["M&M", "Mahindra & Mahindra"],
    "MARUTI": ["Maruti Suzuki", "Maruti"], "HINDUNILVR": ["HUL", "Hindustan Unilever"], "BAJFINANCE": ["Bajaj Finance"],
    "LICI": ["LIC"], "TMPV": ["Tata Motors"], "TATASTEEL": ["Tata Steel"], "WIPRO": ["Wipro"], "HCLTECH": ["HCL Tech", "HCLTech"],
    "SUNPHARMA": ["Sun Pharma"], "ADANIENT": ["Adani Enterprises"], "ADANIPORTS": ["Adani Ports"], "ONGC": ["ONGC"],
    "NTPC": ["NTPC"], "POWERGRID": ["Power Grid"], "ULTRACEMCO": ["UltraTech"], "ASIANPAINT": ["Asian Paints"],
    "TITAN": ["Titan"], "NESTLEIND": ["Nestle India"], "JSWSTEEL": ["JSW Steel"], "COALINDIA": ["Coal India"],
    "ETERNAL": ["Zomato", "Eternal"], "PAYTM": ["Paytm"], "NYKAA": ["Nykaa"], "INDIGO": ["IndiGo"],
    "DRREDDY": ["Dr Reddy", "Dr. Reddy"], "BAJAJ-AUTO": ["Bajaj Auto"], "HEROMOTOCO": ["Hero MotoCorp"],
    "EICHERMOT": ["Eicher Motors", "Royal Enfield"], "TECHM": ["Tech Mahindra"], "BPCL": ["BPCL"], "IOC": ["Indian Oil", "IOC"],
    "HAL": ["HAL", "Hindustan Aeronautics"], "BEL": ["Bharat Electronics"], "IRCTC": ["IRCTC"], "VEDL": ["Vedanta"],
}
_tagger = None
_tagger_caps = None                       # for headlines written in capitals (RedBox, Walter Bloomberg)
_alias_to_sym: dict[str, str] = {}
_upper_to_sym: dict[str, str] = {}


def _build_tagger():
    global _tagger, _tagger_caps, _alias_to_sym, _upper_to_sym
    table = {}
    for sym, m in universe.members.items():
        name = re.sub(r"\s*\(.*?\)", "", m["name"])
        name = re.sub(r"\b(Ltd\.?|Limited)\s*$", "", name).strip(" .,")
        if len(name) >= 8 and " " in name:
            table[name] = sym
        if len(sym) >= 5 and sym.isalpha():           # tickers used as-is in headlines (e.g. HDFCBANK)
            table.setdefault(sym, sym)
    for sym, names in ALIASES.items():
        if sym in universe.members:
            for n in names:
                table[n] = sym
    if not table:
        return
    # Longer phrases that contain a company's name but mean something else.
    for phrase in ("Reserve Bank of India", "Securities and Exchange Board of India", "Life Insurance Corporation",
                   "Press Trust of India", "Government of India", "Bank of India Act"):
        table.setdefault(phrase, "")
    _alias_to_sym = table
    alts = sorted(table, key=len, reverse=True)
    _tagger = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(a) for a in alts) + r")(?![A-Za-z0-9])")
    _upper_to_sym = {}
    for a in alts:
        _upper_to_sym.setdefault(a.upper(), table[a])
    _tagger_caps = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(a.upper()) for a in alts) + r")(?![A-Za-z0-9])")
    # Re-tag stored headlines so improvements to the name list apply to history too.
    for nid, title in nse.db.execute("SELECT id, title FROM news").fetchall():
        nse.db.execute("UPDATE news SET tags = ? WHERE id = ?", (tag(title), nid))
    nse.db.commit()


def tag(title: str) -> str:
    if _tagger is None:
        _build_tagger()
    if _tagger is None:
        return ""
    letters = [c for c in title if c.isalpha()]
    if _tagger_caps is not None and letters and sum(c.isupper() for c in letters) / len(letters) > 0.7:
        found = (_upper_to_sym.get(m) for m in _tagger_caps.findall(title.upper()))
    else:
        found = (_alias_to_sym[m] for m in _tagger.findall(title))
    return ",".join(dict.fromkeys(s for s in found if s))


# ---- polling ---------------------------------------------------------------
def _clean(title: str, source: str) -> str:
    title = re.sub(r"\s+", " ", title).strip()
    return re.sub(r"\s+[-|]\s+[^-|]{2,40}$", "", title) if "news.google.com" in source else title


async def _fetch(client: httpx.AsyncClient, source: str, cat: str, url: str) -> int:
    try:
        r = await client.get(url)
        r.raise_for_status()
    except Exception:
        return 0
    # Parsing, company tagging and storing are CPU and database work: keep them off the event loop.
    return await asyncio.to_thread(_store, r.content, source, cat, url)


def _store(content: bytes, source: str, cat: str, url: str) -> int:
    now = time.time()
    entries = feedparser.parse(content).entries[:60]
    # A source seen for the first time brings a backlog; if it carries no dates, don't let
    # that backlog pose as breaking news.
    known = nse.db.execute("SELECT 1 FROM news WHERE source = ? LIMIT 1", (source,)).fetchone()
    undated_base = now if known else now - 6 * 3600
    for pos, e in enumerate(entries):
        raw = (e.get("title") or "").strip()
        if not raw:
            continue
        via_google = "news.google.com" in url
        title = _clean(raw, url)
        src = source
        if source in ("Google News", "*"):
            src = (e.get("source") or {}).get("title") or source
        ts = calendar.timegm(e.published_parsed) if e.get("published_parsed") else None
        if ts is None or ts > now:
            ts = undated_base - pos        # undated feeds: keep the feed's own order
        if now - ts > 3 * 86400:
            continue
        if via_google and source in ("PIB",) and re.search(r"Media Invitations|Photo Gallery", title):
            continue
        nid = hashlib.sha1(re.sub(r"[^a-z0-9ऀ-ॿ]+", "", title.lower()).encode()).hexdigest()[:20]
        nse.db.execute("INSERT OR IGNORE INTO news VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (nid, src, cat, title, e.get("link") or "", ts, now, tag(title)))
    return 1


_ok: dict[str, bool] = {}


async def poll_once(client: httpx.AsyncClient) -> None:
    # Publishers' own feeds every cycle; Google News searches every third, to stay well within its limits.
    n = status["polls"]
    batch = [f for f in FEEDS if "news.google.com" not in f[2] or n % 3 == 0]
    results = await asyncio.gather(*[_fetch(client, s, c, u) for s, c, u in batch])
    for (_s, _c, url), ok in zip(batch, results):
        _ok[url] = bool(ok)
    nse.db.execute("DELETE FROM news WHERE ts < ?", (time.time() - 14 * 86400,))
    nse.db.commit()
    status.update(last_poll=time.time(), sources_ok=sum(_ok.values()), sources_total=len(FEEDS), polls=n + 1)


async def poll_forever() -> None:
    async with httpx.AsyncClient(headers=HEADERS, timeout=20, follow_redirects=True) as client:
        while True:
            try:
                await poll_once(client)
            except Exception as exc:
                log.warning("news poll failed: %s", exc)
            await asyncio.sleep(POLL_SECONDS)


KEYS = ("source", "cat", "title", "link", "ts", "tags")


def query(cat: str = "ALL", text: str = "", watch: list[str] | None = None, limit: int = 200) -> dict:
    where, args = [], []
    cat = (cat or "ALL").upper()
    if cat in CATEGORIES:
        where.append("cat = ?")
        args.append(cat)
    if text:
        where.append("title LIKE ?")
        args.append(f"%{text}%")
    if watch is not None:
        where.append("tags != ''")
    sql = f"SELECT {', '.join(KEYS)} FROM news" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts DESC LIMIT ?"
    rows = [dict(zip(KEYS, r)) for r in nse.db.execute(sql, (*args, 3000 if watch is not None else limit))]
    for r in rows:
        r["tags"] = [t for t in r["tags"].split(",") if t]
    if watch is not None:
        wanted = set(watch)
        rows = [r for r in rows if wanted.intersection(r["tags"])][:limit]
    total = nse.db.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    return {"items": rows, "stored": total, "categories": CATEGORIES, **status}


async def company(name: str) -> list[dict]:
    """Recent headlines mentioning a company, via Google News' RSS search."""
    key = "news:co:" + name.lower()
    hit = nse.cache_get(key, 900)
    if hit is not None:
        return hit
    clean = name.replace("Limited", "").replace("Ltd.", "").replace("Ltd", "").strip()
    url = f"https://news.google.com/rss/search?q={quote_plus(chr(34) + clean + chr(34))}+when:30d&hl=en-IN&gl=IN&ceid=IN:en"
    items = []
    try:
        async with httpx.AsyncClient(headers=HEADERS, timeout=20, follow_redirects=True) as client:
            r = await client.get(url)
        for e in feedparser.parse(r.content).entries:
            src = (e.get("source") or {}).get("title") or ""
            title = (e.get("title") or "").strip()
            if src and title.endswith(" - " + src):
                title = title[: -len(src) - 3]
            ts = calendar.timegm(e.published_parsed) if e.get("published_parsed") else None
            if title:
                items.append({"title": title, "link": e.get("link") or "", "source": src, "ts": ts})
    except Exception:
        return []
    cutoff = time.time() - 45 * 86400
    items = sorted((i for i in items if (i["ts"] or 0) > cutoff), key=lambda i: i["ts"] or 0, reverse=True)[:60]
    nse.cache_put(key, items)
    return items
