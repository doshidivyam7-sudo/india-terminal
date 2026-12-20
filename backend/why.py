"""Why it moved: today's biggest movers, each with what the company filed and what the news said in the last two days,
so a 6% move arrives with its likely reason next to it."""
import re

from . import nse

NOISE = re.compile(r"trading window|loss of share certificate|duplicate share|newspaper|copy of (the )?public|certificate under regulation 74|"
                   r"compliance certificate|closure of trading|reg(ulation)? ?74\(5\)|investor complaints|statement of deviation", re.I)


def _head(summary: str) -> str:
    s = re.sub(r"^BSE \d+ \| ", "", summary or "")
    return re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", s, flags=re.I).strip()


def reasons(sym: str, days: int = 2, limit: int = 3) -> dict:
    fl = []
    for summary, link, published in nse.db.execute(
            "SELECT summary, link, published FROM filings WHERE symbol = ? AND published >= datetime('now', 'localtime', ?) ORDER BY published DESC LIMIT 20",
            (sym, f"-{int(days)} day")).fetchall():
        h = _head(summary)
        if NOISE.search(h) or any(h[:60] == x["text"][:60] for x in fl):
            continue
        fl.append({"text": h[:200], "link": link, "published": published})
        if len(fl) >= limit:
            break
    nw = []
    for title, link, ts, source in nse.db.execute(
            "SELECT title, link, ts, source FROM news WHERE (',' || tags || ',') LIKE ? AND ts >= CAST(strftime('%s', 'now', ?) AS REAL) ORDER BY ts DESC LIMIT ?",
            (f"%,{sym},%", f"-{int(days)} day", limit)).fetchall():
        nw.append({"text": title, "link": link, "ts": ts, "source": source})
    return {"filings": fl, "news": nw}


def movers(n: int = 30, min_move: float = 3.0, mine_only: bool = False) -> dict:
    from . import notify, react, universe
    watch = notify._watch()
    rows = [r for r in universe.rows() if r.get("chg") is not None]
    for s in watch:                                     # your names even when outside the index universe
        if not any(r["symbol"] == s for r in rows):
            q = react.quote(s) or {}
            if q.get("chg") is not None:
                rows.append({"symbol": s, "name": s, "last": q.get("last"), "chg": q.get("chg")})
    if mine_only:
        rows = [r for r in rows if r["symbol"] in watch]
    rows = sorted((r for r in rows if abs(r["chg"]) >= min_move or (mine_only and r["symbol"] in watch)), key=lambda r: -abs(r["chg"]))[:n]
    out = []
    for r in rows:
        why = reasons(r["symbol"])
        out.append({"symbol": r["symbol"], "name": r.get("name"), "industry": r.get("industry"), "last": r.get("last"), "chg": r["chg"],
                    "vol_ratio": r.get("vol_ratio"), "mine": r["symbol"] in watch, **why,
                    "explained": bool(why["filings"] or why["news"])})
    sectors = {}
    for r in universe.rows():
        if r.get("chg") is not None and r.get("industry"):
            sectors.setdefault(r["industry"], []).append(r["chg"])
    for r in out:                                       # a move with its sector is the market, not the company
        s = sectors.get(r.get("industry") or "", [])
        r["sector_chg"] = round(sum(s) / len(s), 2) if len(s) >= 3 else None
    return {"items": out}


def line(sym: str) -> str:
    """The likeliest reason in one line, for a Telegram alert."""
    w = reasons(sym, 2, 1)
    if w["filings"]:
        return "Latest filing: " + w["filings"][0]["text"][:160]
    if w["news"]:
        return "In the news: " + w["news"][0]["text"][:160]
    return "No filing or news on it in the last two days."
