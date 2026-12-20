"""Fund raising and dilution: QIPs, preferential issues, warrants (and who gets them), rights issues and share
allotments, read from the filings, with the dilution worked out against the shares already in issue."""
import asyncio
import re
import time

from . import nse

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS funding (
        id TEXT PRIMARY KEY, symbol TEXT, company TEXT, filed TEXT, kind TEXT, stage TEXT, shares REAL, price REAL, amount_cr REAL,
        dilution_pct REAL, promoter INTEGER, detail TEXT, link TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS funding_filed ON funding (filed);
    """
)
nse.db.commit()

status = {"scanned": 0, "last": None}
listeners = []

KINDS = [
    ("QIP", re.compile(r"qualified institution(al|s)? placement|\bqip\b", re.I)),
    ("RIGHTS", re.compile(r"rights issue|rights entitlement", re.I)),
    ("WARRANTS", re.compile(r"warrants?", re.I)),
    ("PREFERENTIAL", re.compile(r"preferential (issue|allotment|basis)", re.I)),
    ("FCCB / NCD", re.compile(r"foreign currency convertible|fccb|non[- ]convertible debenture", re.I)),
    ("ALLOTMENT", re.compile(r"allotment of [\d,]+ (fully paid[- ]up )?equity shares", re.I)),
]
SKIP = re.compile(r"esop|esos|employee stock|stock option|sweat|trading window|newspaper|listing approval|in[- ]principle approval for listing|"
                  r"corrigendum|clarification|postal ballot results|scrutini[sz]er", re.I)
STAGE = [("allotted", re.compile(r"allot", re.I)), ("approved by board", re.compile(r"board[^.]{0,40}approv|approv[^.]{0,40}board", re.I)),
         ("shareholders approved", re.compile(r"shareholders|special resolution|egm|postal ballot", re.I)),
         ("launched / priced", re.compile(r"floor price|issue price|launch|opened|opening", re.I))]
SHARES = re.compile(r"([\d,]{4,})\s*(?:nos?\.?\s*)?(?:fully paid[- ]up\s+)?(?:convertible\s+)?(?:equity shares|warrants|shares)", re.I)
PRICE = re.compile(r"(?:issue price|price|at a price|at)\s*(?:of\s*)?(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d+)?)", re.I)
AMOUNT = re.compile(r"(?:aggregat\w*|amount|size|raise|raising|upto|up to|total)[^.]{0,40}?(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d+)?)\s*(crores?|cr|lakhs?)", re.I)


def _num(s):
    try:
        return float(s.replace(",", ""))
    except (TypeError, ValueError):
        return None


def parse(summary: str) -> dict | None:
    s = re.sub(r"^BSE \d+ \| ", "", summary or "")
    if SKIP.search(s):
        return None
    kind = next((k for k, rx in KINDS if rx.search(s)), None)
    if not kind:
        return None
    if kind == "ALLOTMENT" and not re.search(r"preferential|warrant|qip|rights|conversion", s, re.I):
        return None                                   # plain allotments are usually ESOPs or bonus shares
    stage = next((name for name, rx in STAGE if rx.search(s)), "announced")
    sh = [_num(m.group(1)) for m in SHARES.finditer(s)]
    shares = max([x for x in sh if x], default=None)
    pm = PRICE.search(s)
    price = _num(pm.group(1)) if pm else None
    am = AMOUNT.search(s)
    amount = None
    if am:
        v = _num(am.group(1))
        amount = v / 100 if v and am.group(2).lower().startswith("lakh") else v
    if amount is None and shares and price:
        amount = round(shares * price / 1e7, 2)
    return {"kind": kind, "stage": stage, "shares": shares, "price": price, "amount_cr": amount,
            "promoter": 1 if re.search(r"promoter", s, re.I) else 0, "detail": re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", s, flags=re.I)[:300]}


def _shares_out(sym: str | None) -> float | None:
    from . import universe
    if not sym:
        return None
    r = next((x for x in universe.rows() if x["symbol"] == sym), None)
    if r and r.get("mcap") and r.get("last"):
        return r["mcap"] / r["last"]
    return None


def scan(days: int = 120, live: bool = False) -> int:
    from . import redflags
    n = 0
    rows = nse.db.execute(
        "SELECT f.id, f.symbol, f.company, f.published, f.summary, f.link FROM filings f LEFT JOIN funding g ON g.id = f.id "
        "WHERE g.id IS NULL AND f.published >= date('now', ?) AND (lower(f.summary) LIKE '%preferential%' OR lower(f.summary) LIKE '%warrant%' "
        "OR lower(f.summary) LIKE '%qualified institution%' OR lower(f.summary) LIKE '%qip%' OR lower(f.summary) LIKE '%rights issue%' "
        "OR lower(f.summary) LIKE '%allotment of%' OR lower(f.summary) LIKE '%fccb%' OR lower(f.summary) LIKE '%fund rais%')",
        (f"-{int(days)} day",)).fetchall()
    events = []
    for fid, sym, company, filed, summary, link in rows:
        status["scanned"] += 1
        p = parse(summary)
        sym = sym or redflags._symbol(company)
        if not p:
            nse.db.execute("INSERT OR IGNORE INTO funding (id, seen) VALUES (?, ?)", (fid, time.time()))
            continue
        out = _shares_out(sym)
        dil = round(p["shares"] / (out + p["shares"]) * 100, 2) if p["shares"] and out else None
        if dil is not None and dil > 60:
            dil = None                                # a parse that implies more than 60% dilution is more likely a misread
        nse.db.execute("INSERT OR IGNORE INTO funding VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (fid, sym, company, filed, p["kind"], p["stage"], p["shares"], p["price"], p["amount_cr"], dil, p["promoter"], p["detail"], link, time.time()))
        n += 1
        if live:
            events.append({"symbol": sym, "company": company, "filed": filed, **p, "dilution_pct": dil, "link": link})
    nse.db.commit()
    for ev in events:
        for fn in listeners:
            try:
                fn(ev)
            except Exception:
                pass
    return n


async def run_forever() -> None:
    await asyncio.sleep(110)
    await asyncio.to_thread(scan, 365, False)
    while True:
        try:
            await asyncio.to_thread(scan, 3, True)
            status["last"] = time.time()
        except Exception:
            pass
        await asyncio.sleep(120)


def market(days: int = 90) -> dict:
    from . import notify
    watch = notify._watch()
    keys = ("symbol", "company", "filed", "kind", "stage", "shares", "price", "amount_cr", "dilution_pct", "promoter", "detail", "link")
    rows = [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM funding WHERE kind IS NOT NULL AND filed >= date('now', ?) ORDER BY filed DESC", (f"-{int(days)} day",)).fetchall()]
    for r in rows:
        r["mine"] = r["symbol"] in watch
    return {"items": rows, **status}


def company(sym: str) -> list[dict]:
    keys = ("symbol", "company", "filed", "kind", "stage", "shares", "price", "amount_cr", "dilution_pct", "promoter", "detail", "link")
    return [dict(zip(keys, r)) for r in nse.db.execute(f"SELECT {', '.join(keys)} FROM funding WHERE kind IS NOT NULL AND symbol = ? ORDER BY filed DESC",
                                                       (sym.upper(),)).fetchall()]
