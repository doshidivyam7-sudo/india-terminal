"""Capex and acquisitions: every filing about new capacity, plant commissioning, commercial production, or buying a
company or business, opened and read for the amount, then set against the company's annual revenue."""
import asyncio
import re
import time

from . import nse, orders, results, rsum

nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS growth (
        key TEXT PRIMARY KEY, link TEXT, symbol TEXT, company TEXT, filed TEXT, kind TEXT, what TEXT, value_cr REAL,
        ttm_rev_cr REAL, ratio REAL, snippet TEXT, summary TEXT, seen REAL);
    CREATE INDEX IF NOT EXISTS growth_filed ON growth (filed);
    CREATE INDEX IF NOT EXISTS growth_link ON growth (link);
    """
)
nse.db.commit()

status = {"read": 0, "last": None, "error": None}
listeners = []

CAPEX = re.compile(r"commercial production|commercial operation|commission(ing|ed)|capacity (expansion|addition|enhancement|augmentation)|"
                   r"expansion of (the )?(existing )?(capacity|plant|manufacturing|facility)|new (plant|facility|manufacturing (unit|facility)|unit)|"
                   r"greenfield|brownfield|capital expenditure|\bcapex\b|setting up (of )?(a )?(new )?(plant|unit|facility|factory)|"
                   r"(plant|facility|unit) (has been |was )?(inaugurated|started|operationali[sz]ed)", re.I)
ACQ = re.compile(r"\bacqui(re|red|ring|sition)\b|amalgamation|scheme of arrangement|\bmerger\b|business transfer agreement|slump sale|"
                 r"share purchase agreement|takeover of", re.I)
NOT_ACQ = re.compile(r"regulation 29|regulation 31|reg\.? ?(29|31)\b|regulation 3\(1\)|regulation 10|substantial acquisition of shares|open offer|"
                     r"public announcement|esop|employee stock|\besps\b|\brsus?\b|regulation 7\(|insider trading|creation of (pledge|encumbrance)|"
                     r"release of (pledge|encumbrance)|acquisition of (equity )?shares by|record date|postal ballot|newspaper|trading window|"
                     r"intimation of (book closure|record)|loss of share certificate|duplicate share", re.I)
FIND = ("(lower(summary) LIKE '%commercial production%' OR lower(summary) LIKE '%commercial operation%' OR lower(summary) LIKE '%commission%' "
        "OR lower(summary) LIKE '%capacity%' OR lower(summary) LIKE '%expansion%' OR lower(summary) LIKE '%new plant%' OR lower(summary) LIKE '%greenfield%' "
        "OR lower(summary) LIKE '%brownfield%' OR lower(summary) LIKE '%capex%' OR lower(summary) LIKE '%capital expenditure%' OR lower(summary) LIKE '%setting up%' "
        "OR lower(summary) LIKE '%acqui%' OR lower(summary) LIKE '%amalgamation%' OR lower(summary) LIKE '%merger%' OR lower(summary) LIKE '%business transfer%' "
        "OR lower(summary) LIKE '%slump sale%' OR lower(summary) LIKE '%share purchase agreement%' OR lower(summary) LIKE '%inaugurat%')")


def classify(summary: str) -> tuple[str, str] | None:
    """(kind, a few words on what) or None. CAPEX wins over ACQ when both appear (e.g. 'acquisition of land for a new plant')."""
    s = summary or ""
    if re.search(r"newspaper|copy of (the )?public|trading window|commission(er)? of income|election commission|securities and exchange commission|"
                 r"commission agent|commission (income|paid|expense)|sitting fee", s, re.I):
        return None
    m = CAPEX.search(s)
    if m:
        what = "Commercial production / commissioning" if re.search(r"commercial (production|operation)|commission|inaugurat|operationali", m.group(0), re.I) \
            else "Capacity expansion / new plant"
        return "CAPEX", what
    if re.search(r"to be incorporated|incorporation of (a )?(new )?(wholly[- ]owned )?subsidiar", s, re.I):
        return None
    if ACQ.search(s) and not NOT_ACQ.search(s):
        what = "Merger / amalgamation" if re.search(r"amalgamation|merger|scheme of arrangement", s, re.I) else \
            "Business transfer / slump sale" if re.search(r"business transfer|slump sale", s, re.I) else "Acquisition"
        return "ACQ", what
    return None


def _head(summary: str) -> str:
    s = re.sub(r"^BSE \d+ \| ", "", summary or "")
    return re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", s, flags=re.I).strip()


def _todo(limit: int = 8) -> list[tuple]:
    rows = nse.db.execute(f"SELECT f.link, f.symbol, f.company, f.published, f.summary FROM filings f LEFT JOIN growth g ON g.link = f.link "
                          f"WHERE g.link IS NULL AND f.published > date('now', '-60 day') AND {FIND.replace("summary", "f.summary")} ORDER BY f.published DESC LIMIT ?",
                          (limit * 6,)).fetchall()
    out = []
    for link, sym, company, filed, summary in rows:
        c = classify(summary)
        if c:
            out.append((link, sym, company, filed, summary, *c))
        else:                                       # remember that it was looked at
            nse.db.execute("INSERT OR IGNORE INTO growth (key, link, filed, kind, seen) VALUES (?, ?, ?, 'SKIP', ?)",
                           ("skip:" + link, link, filed, time.time()))
    nse.db.commit()
    return out[:limit]


async def run_forever() -> None:
    from . import redflags
    await asyncio.sleep(130)
    while True:
        try:
            todo = await asyncio.to_thread(_todo)
            for link, sym, company, filed, summary, kind, what in todo:
                sym = sym or redflags._symbol(company)
                key = f"{sym or company}|{filed[:10]}|{kind}"
                old = await asyncio.to_thread(lambda: nse.db.execute("SELECT value_cr FROM growth WHERE key = ?", (key,)).fetchone())
                text = ""
                if link.lower().endswith(".pdf"):
                    try:
                        text = await rsum._text_fast(link)
                    except Exception:
                        text = ""
                val, _note, snip = orders.order_value(summary + " " + text[:20000])
                if old is not None and (old[0] or not val):     # the same event filed twice: keep the first unless this one names the amount
                    await asyncio.to_thread(nse.db.execute, "INSERT OR IGNORE INTO growth (key, link, filed, kind, seen) VALUES (?, ?, ?, 'DUP', ?)",
                                            ("dup:" + link, link, filed, time.time()))
                    await asyncio.to_thread(nse.db.commit)
                    continue
                if sym:
                    try:
                        await asyncio.wait_for(results.ensure_history(sym), 15)
                    except Exception:
                        pass
                rev = await asyncio.to_thread(orders._ttm_revenue, sym)
                ratio = round(val / rev * 100, 1) if val and rev else None
                head = _head(summary)
                await asyncio.to_thread(nse.db.execute, "INSERT OR REPLACE INTO growth (key, link, symbol, company, filed, kind, what, value_cr, ttm_rev_cr, "
                                        "ratio, snippet, summary, seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                        (key, link, sym, company, filed, kind, what, val, rev, ratio, snip[:300], head[:400], time.time()))
                await asyncio.to_thread(nse.db.commit)
                status["read"] += 1
                if old is None and filed >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)):
                    ev = {"kind": kind, "what": what, "symbol": sym, "company": company, "filed": filed, "value_cr": val, "ttm_rev_cr": rev,
                          "ratio": ratio, "link": link, "snippet": snip, "summary": head[:250]}
                    for fn in listeners:
                        try:
                            fn(ev)
                        except Exception:
                            pass
                await asyncio.sleep(0.5)
            status.update(last=time.time(), error=None)
            await asyncio.sleep(5 if todo else 60)
        except Exception as exc:
            status["error"] = type(exc).__name__
            await asyncio.sleep(60)


KEYS = ("symbol", "company", "filed", "kind", "what", "value_cr", "ttm_rev_cr", "ratio", "snippet", "summary", "link")


def market(days: int = 60, kind: str | None = None) -> dict:
    from . import notify
    watch = notify._watch()
    sql = f"SELECT {', '.join(KEYS)} FROM growth WHERE kind IN ('CAPEX', 'ACQ') AND filed >= date('now', ?)"
    args = [f"-{int(days)} day"]
    if kind in ("CAPEX", "ACQ"):
        sql += " AND kind = ?"
        args.append(kind)
    rows = [dict(zip(KEYS, r)) for r in nse.db.execute(sql + " ORDER BY filed DESC", args).fetchall()]
    for r in rows:
        r["mine"] = r["symbol"] in watch
    return {"items": rows, **status}


def company(sym: str) -> list[dict]:
    return [dict(zip(KEYS, r)) for r in nse.db.execute(f"SELECT {', '.join(KEYS)} FROM growth WHERE symbol = ? AND kind IN ('CAPEX', 'ACQ') "
                                                       "ORDER BY filed DESC", (sym.upper(),)).fetchall()]
