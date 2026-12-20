"""The command bar's brain: find a company however it is typed, understand plain-English requests,
and search filings, news, offer documents and transcripts in one go."""
import difflib
import re
import time

from . import concalls, drhp, filings, news, nse, react, universe

# what people call companies -> NSE symbol (used only if the symbol is listed)
ALIAS = {
    "SBI": "SBIN", "STATE BANK": "SBIN", "HDFC": "HDFCBANK", "HDFC BANK": "HDFCBANK", "ICICI": "ICICIBANK", "AXIS": "AXISBANK",
    "KOTAK": "KOTAKBANK", "L&T": "LT", "LNT": "LT", "LARSEN": "LT", "RIL": "RELIANCE", "INFOSYS": "INFY", "HUL": "HINDUNILVR",
    "AIRTEL": "BHARTIARTL", "BHARTI": "BHARTIARTL", "BAJAJ FINANCE": "BAJFINANCE", "BAJAJ FINSERV": "BAJAJFINSV", "MAHINDRA": "M&M",
    "MNM": "M&M", "ZOMATO": "ETERNAL", "LIC": "LICI", "SUN PHARMA": "SUNPHARMA", "DR REDDY": "DRREDDY", "DR REDDYS": "DRREDDY",
    "ULTRATECH": "ULTRACEMCO", "ASIAN PAINTS": "ASIANPAINT", "POLICYBAZAAR": "POLICYBZR", "PB FINTECH": "POLICYBZR", "DMART": "DMART",
    "AVENUE SUPERMARTS": "DMART", "MARUTI SUZUKI": "MARUTI", "TATA STEEL": "TATASTEEL", "TATA POWER": "TATAPOWER", "TATA CONSUMER": "TATACONSUM",
    "HINDUSTAN UNILEVER": "HINDUNILVR", "JSW": "JSWSTEEL", "ADANI PORTS": "ADANIPORTS", "ADANI ENT": "ADANIENT", "INDIGO": "INDIGO",
    "INTERGLOBE": "INDIGO", "NYKAA": "NYKAA", "PAYTM": "PAYTM", "BOB": "BANKBARODA", "BANK OF BARODA": "BANKBARODA", "PNB": "PNB",
    "HCL": "HCLTECH", "TECH M": "TECHM", "TECH MAHINDRA": "TECHM", "POWERGRID": "POWERGRID", "POWER GRID": "POWERGRID", "COAL INDIA": "COALINDIA",
    "BRITANNIA": "BRITANNIA", "NESTLE": "NESTLEIND", "DIVIS": "DIVISLAB", "EICHER": "EICHERMOT", "HERO": "HEROMOTOCO", "BAJAJ AUTO": "BAJAJ-AUTO",
    "KWALITY PHARMA": "KPL", "HAL": "HAL", "BEL": "BEL", "IRCTC": "IRCTC", "SWIGGY": "SWIGGY",
}

# words that name a screen for one company
SEC_INTENT = {
    "RQ": "results result earnings quarterly quarter numbers q1 q2 q3 q4",
    "GP": "chart graph price prices",
    "FA": "financials financial fundamentals balance sheet pnl income cashflow ratios statements",
    "RV": "valuation peers peer comps comparables relative multiples",
    "DCF": "dcf intrinsic",
    "CN": "filings filing announcements announcement news headlines",
    "CC": "concall concalls transcript transcripts call",
    "CACS": "dividend dividends bonus split splits actions buyback",
    "TA": "technicals technical rsi macd indicators",
    "TN": "thesis",
    "NOTE": "note notes",
    "DES": "about profile description business overview des",
    "HP": "history historical",
    "SEAG": "seasonality seasonal",
    "COMP": "beta correlation",
    "SHP": "shareholding holding holders ownership owners pledge pledged promoters fii dii",
    "GUID": "guidance credibility promises",
    "FLAG": "flags redflags governance",
    "MBU": "monthly updates",
    "VBAND": "band bands rerating re-rating derating",
    "BRK": "breakers breaker",
    "PEER": "season",
    "INS": "insider insiders",
    "PREP": "prep questions",
    "SNAP": "tearsheet snapshot onepager report",
    "CCDIFF": "changes changed diff compare",
    "ORD": "orders order wins mou mous",
    "FUND": "funding dilution qip warrants preferential",
}
# words that name a market-wide screen
MKT_INTENT = {
    "MOST": "gainers losers movers active", "IMAP": "heatmap heat sectors sector", "EQS": "screener screen",
    "IPO": "ipo ipos drhp rhp prospectus", "W": "watchlist", "PORT": "portfolio holdings", "ALRT": "alerts", "BRIEF": "brief",
    "RSUM": "summaries summary", "EVTS": "calendar events", "TG": "telegram", "WEI": "indices markets market index",
    "RF": "funnel coverage", "CALLS": "concalls", "XL": "excel", "HELP": "help", "RES": "results earnings", "N": "news headlines wire",
    "CF": "filings announcements", "AI": "ai assistant",
    "FLAGS": "flags redflags governance", "OWN": "deals bulk block pledges sast ownership", "SEASON": "preview reactions",
    "GUIDE": "guidance credibility", "MBUS": "monthly", "VBANDS": "rerating re-rating bands", "BRKS": "breakers",
    "INSIDER": "insider insiders", "IDEAS": "ideas idea signals shortlist", "PULSE": "pulse moves", "GROWTH": "capex acquisitions acquisition expansion capacity mergers",
    "MGMTS": "management changes ceo cfo resignations appointments", "WHY": "why moved movers reason", "GURU": "guru gurus superinvestors super investor kacholia kedia",
    "VOLX": "volume spike spikes unusual", "RESDAY": "today", "ORDERS": "orders wins mou mous", "FUNDING": "funding dilution qip qips warrants preferential",
    "US": "adr adrs fda usfda overnight",
}
PERIOD = {"1d", "5d", "1w", "1m", "3m", "6m", "ytd", "1y", "2y", "3y", "5y", "10y", "max"}
FILLER = {"of", "for", "the", "show", "me", "open", "get", "on", "in", "a", "an", "to", "latest", "recent", "please", "what", "is", "are", "stock", "share", "ltd", "limited"}
_SEC = {w: fn for fn, words in SEC_INTENT.items() for w in words.split()}
_MKT = {w: fn for fn, words in MKT_INTENT.items() for w in words.split()}


_watch_memo = {"at": 0.0, "set": set()}
_px_memo = {"at": 0.0, "px": {}}
_cache: dict = {}


def _watch() -> set:
    if time.time() - _watch_memo["at"] > 20:
        try:
            _watch_memo["set"] = ({r[0] for r in nse.db.execute("SELECT symbol FROM watchlist").fetchall()}
                                  | {r[0] for r in nse.db.execute("SELECT symbol FROM holdings").fetchall()})
        except Exception:
            pass
        _watch_memo["at"] = time.time()
    return _watch_memo["set"]


def _px() -> dict:
    if time.time() - _px_memo["at"] > 30 or not _px_memo["px"]:
        try:
            _px_memo["px"] = {r["symbol"]: r for r in universe.rows()}
        except Exception:
            pass
        _px_memo["at"] = time.time()
    return _px_memo["px"]


def _cached(kind: str, q: str, ttl: float, make):
    """Typing repeats the same lookups (backspace, the same word again): answer those from memory."""
    key = (kind, q.strip().lower())
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = make()
    if len(_cache) > 800:
        for k in sorted(_cache, key=lambda k: _cache[k][0])[:400]:
            _cache.pop(k, None)
    _cache[key] = (time.time(), val)
    return val


_names_memo = {"n": 0, "rows": []}


def _names() -> list[tuple]:
    """(symbol, NAME, [name words], compact name) for every listed equity, built once per universe load."""
    if _names_memo["n"] != len(universe.master) or not _names_memo["rows"]:
        rows = []
        for sym, name in universe.master:
            up = re.sub(r"[^A-Z0-9& ]+", " ", name.upper())
            words = [w for w in up.split() if w not in ("LIMITED", "LTD")]
            rows.append((sym, name, words, "".join(words)))
        _names_memo.update(n=len(universe.master), rows=rows)
    return _names_memo["rows"]


def securities(q: str, limit: int = 10) -> list[dict]:
    """Rank companies for whatever was typed: symbol, nickname, any words of the name, or a near miss."""
    q = re.sub(r"\s+", " ", q.strip().upper())
    if not q:
        return []
    toks = [t for t in re.sub(r"[^A-Z0-9& ]+", " ", q).split() if t not in ("LIMITED", "LTD")]
    compact = "".join(toks)
    if not toks:
        return []
    listed = {s for s, _ in universe.master}
    alias = ALIAS.get(q) or ALIAS.get(" ".join(toks))
    alias = alias if alias in listed else None
    watch, scored = _watch(), []
    for sym, name, words, cname in _names():
        if sym == q or sym == compact:
            score = 0
        elif sym == alias:
            score = 1
        elif len(toks) == 1 and sym.startswith(compact):
            score = 2
        elif all(i < len(words) and words[i].startswith(t) for i, t in enumerate(toks)):
            score = 3                                    # the name starts with these words
        elif all(any(w.startswith(t) for w in words) for t in toks):
            score = 4                                    # every word typed starts some word of the name
        elif len(compact) >= 4 and compact in cname:
            score = 5
        elif len(compact) >= 3 and compact in sym:
            score = 6
        else:
            continue
        m = universe.members.get(sym)
        tier = {"N50": 0, "NN50": 1, "MID150": 2, "SML250": 3}.get(m["idx"], 4) if m else 5
        scored.append((score, 0 if sym in watch else 1, tier, len(sym), sym, name))
    if not scored and len(compact) >= 4:                 # a typo: allow each word to be a near miss
        def near(t, w):
            if w.startswith(t):
                return True
            return len(t) >= 5 and abs(len(t) - len(w)) <= 2 and t[0] == w[0] and difflib.SequenceMatcher(None, t, w).ratio() >= 0.8

        for sym, name, words, _cname in _names():
            if all(any(near(t, w) for w in words) for t in toks) or (len(toks) == 1 and near(compact, sym)):
                m = universe.members.get(sym)
                tier = {"N50": 0, "NN50": 1, "MID150": 2, "SML250": 3}.get(m["idx"], 4) if m else 5
                scored.append((7, 0 if sym in watch else 1, tier, len(sym), sym, name))
    scored.sort()
    px = _px()
    out, seen = [], set()
    for score, _w, _t, _l, sym, name in scored:
        if sym in seen:
            continue
        seen.add(sym)
        m, p = universe.members.get(sym) or {}, px.get(sym) or {}
        if not p and len(out) < 4:               # a smaller company: ask for its price; it shows within a few seconds
            react.want(sym)
            p = react.quote(sym) or {}
        out.append({"symbol": sym, "name": name, "industry": m.get("industry", ""), "idx": m.get("idx", ""), "last": p.get("last"),
                    "chg": p.get("chg"), "watch": sym in watch, "score": score})
        if len(out) >= limit:
            break
    return out


def _company(words: list[str]) -> dict | None:
    """The one company these words name, if it is clear enough to act on."""
    if not words:
        return None
    hits = securities(" ".join(words), 3)
    if not hits:
        return None
    top = hits[0]
    if top["score"] <= 3 or (top["score"] <= 5 and (len(hits) == 1 or hits[1]["score"] > top["score"] or top["idx"] or top["watch"])):
        return top
    if top["score"] == 7 and (len(hits) == 1 or top["idx"] or top["watch"]):
        return top
    return None


_codes: dict = {"at": 0.0, "map": {}}


def fn_codes() -> dict:
    """Every function code the screens define (read from web/fn.js), with its title: {code: title}."""
    import pathlib
    p = pathlib.Path(__file__).resolve().parent.parent / "web" / "fn.js"
    try:
        mt = p.stat().st_mtime
        if mt != _codes["at"]:
            _codes.update(at=mt, map=dict(re.findall(r"^def\('([A-Z0-9]+)', '([^']*)'", p.read_text(encoding="utf-8"), re.M)))
    except Exception:
        pass
    return _codes["map"]


def resolve(text: str) -> dict | None:
    """Plain English -> a terminal command. Returns {cmd, label} or None when it is not clear."""
    raw = re.sub(r"\s+", " ", text.strip())
    low = raw.lower()
    if not raw:
        return None
    # a terminal command typed as such: "BBL SNAP", "infy fa", "SNAP BBL", "IDEAS TOP"
    toks = raw.upper().split(" ")
    codes, listed = fn_codes(), {s for s, _ in universe.master}
    if len(toks) >= 2 and toks[0] in listed and toks[1] in codes:
        return {"cmd": " ".join(toks), "label": f"{dict(universe.master).get(toks[0], toks[0])}: {codes[toks[1]]}", "sec": {"symbol": toks[0]}}
    if len(toks) == 2 and toks[0] in codes and toks[1] in listed and toks[1] not in codes:
        return {"cmd": f"{toks[1]} {toks[0]}", "label": f"{dict(universe.master).get(toks[1], toks[1])}: {codes[toks[0]]}", "sec": {"symbol": toks[1]}}
    if toks[0] in codes and toks[0] not in listed:
        return {"cmd": " ".join(toks), "label": codes[toks[0]]}
    # phrases that name one screen: make each a single word before anything else reads the text
    for pat, word in ((r"\bred[- ]?flags?\b", "redflags"), (r"\bvaluation bands?\b|\bp/?e bands?\b", "band"),
                      (r"\b(results? )?(season )?preview\b|\bbar to beat\b", "preview"), (r"\bmonthly (business )?updates?\b", "monthly"),
                      (r"\bthesis breakers?\b", "breakers"), (r"\bbulk (and |& )?block deals?\b|\bbulk deals?\b|\bblock deals?\b", "deals"),
                      (r"\bshare ?holding( pattern)?\b", "shareholding"), (r"\border wins?\b", "orders"),
                      (r"\binsider (trades?|trading|buying|selling)\b", "insider"), (r"\bfund ?rais\w*\b", "funding")):
        low = re.sub(pat, word, low)
    raw = low if low != raw.lower() else raw
    # a screening rule typed straight in: pe<20 roe>18
    if re.search(r"\b[a-z_]{2,10}\s*[<>]=?\s*-?\d", low) and not re.search(r"\b(alert|above|below)\b", low):
        m = re.match(r"^(.*?)\s*(>|<|above|below)\s*(\d[\d,.]*)$", low)
        one = _company(m.group(1).split()) if m else None
        if not one:
            rule = re.sub(r"^(screen|screener|eqs|where|find|stocks with|companies with)\s+", "", low).replace(" and ", " ")
            return {"cmd": f"EQS WHERE {rule}", "label": f"Screen the Nifty 500 where {rule}"}
    # price alert: "alert sbin above 900", "sbin > 900"
    m = re.match(r"^(?:alert\s+(?:me\s+)?(?:when\s+|if\s+)?)?(.+?)\s*(>|<|above|below|crosses|over|under)\s*(\d[\d,.]*)$", low)
    if m:
        co = _company([w for w in m.group(1).split() if w not in FILLER and w not in ("goes", "falls", "rises", "is", "alert")])
        if co:
            op = ">" if m.group(2) in (">", "above", "crosses", "over") else "<"
            level = m.group(3).replace(",", "")
            return {"cmd": f"ALRT {co['symbol']} {op} {level}", "label": f"Alert me when {co['name']} goes {'above' if op == '>' else 'below'} {level}"}
    # comparison: "infy vs tcs vs wipro", "compare sbin hdfc bank"
    parts = re.split(r"\s+(?:vs\.?|versus|v/s|against)\s+", low)
    if len(parts) == 1 and low.startswith("compare "):
        parts = re.split(r"\s+(?:and|with|,)\s+|,\s*", low[8:])
    if len(parts) >= 2:
        period = next((w.upper() for w in parts[-1].split() if w in PERIOD), "")
        cos = [_company([w for w in p.split() if w not in FILLER and w not in PERIOD and w != "compare"]) for p in parts]
        if all(cos):
            syms = [c["symbol"] for c in cos]
            return {"cmd": f"{syms[0]} REL {' '.join(syms[1:])} {period}".strip(), "label": "Compare " + ", ".join(c["name"] for c in cos)}
    # watchlist: "add lt", "watch kwality pharma"
    m = re.match(r"^(?:add|watch|track|follow)\s+(.+?)(?:\s+to\s+(?:my\s+)?watchlist)?$", low)
    if m:
        co = _company([w for w in m.group(1).split() if w not in FILLER])
        if co:
            return {"cmd": f"W ADD {co['symbol']}", "label": f"Add {co['name']} to your watchlist"}
    m = re.match(r"^(?:deep ?dive|dd)\s+(?:on\s+|into\s+)?(.+)$", low)
    if m:
        co = _company([w for w in m.group(1).split() if w not in FILLER])
        if co:
            return {"cmd": f"DD {co['symbol']}", "label": f"Deep dive on {co['name']} across six windows"}

    words = [w for w in re.findall(r"[a-z0-9&.'-]+", low)]
    periods = [w.upper() for w in words if w in PERIOD]
    rest = [w for w in words if w not in PERIOD]
    # the company may be the whole phrase ("state bank of india"), so try before stripping intent words
    whole = _company([w for w in rest if w not in FILLER]) if rest else None
    if whole and whole["score"] <= 3:
        return {"cmd": whole["symbol"] if not periods else f"{whole['symbol']} GP {periods[0]}", "label": f"{whole['name']}: all functions", "sec": whole}
    intents = [w for w in rest if w in _SEC or w in _MKT]
    name_words = [w for w in rest if w not in FILLER and w not in _SEC and w not in _MKT]
    co = _company(name_words)
    lead = next((w for w in rest if w not in FILLER), "")
    if lead in ("ipo", "ipos", "drhp", "rhp", "prospectus") and len(rest) > 1:
        topic = " ".join(w for w in rest if w not in FILLER and w != lead)
        return {"cmd": f"IPO FIND {topic}", "label": f"Search SEBI offer documents for “{topic}”"}
    if lead in ("news", "headlines", "filings", "filing", "announcements", "search", "find") and (not co or co["score"] >= 4):
        topic = " ".join(w for w in rest if w not in FILLER and w != lead)
        if topic:
            return ({"cmd": f"N {topic}", "label": f"News mentioning “{topic}”"} if lead in ("news", "headlines")
                    else {"cmd": f"FS {topic}", "label": f"Search every filing since 2020 for “{topic}”"})
    if co:
        fn = next((_SEC[w] for w in intents if w in _SEC), None)
        if not fn and periods:
            fn = "GP"
        if fn:
            args = " ".join(periods) if fn in ("GP", "HP", "COMP") else ""
            return {"cmd": f"{co['symbol']} {fn} {args}".strip(), "label": f"{co['name']}: {_FN_LABEL.get(fn, fn)}", "sec": co}
        return {"cmd": co["symbol"], "label": f"{co['name']}: all functions", "sec": co}
    if intents:
        fn = next((_MKT[w] for w in intents if w in _MKT), None)
        topic = " ".join(name_words)
        if fn in ("N", "CF") and topic:
            return ({"cmd": f"N {topic}", "label": f"News mentioning “{topic}”"} if fn == "N"
                    else {"cmd": f"FS {topic}", "label": f"Search every filing since 2020 for “{topic}”"})
        if fn == "IPO" and topic:
            return {"cmd": f"IPO FIND {topic}", "label": f"Search SEBI offer documents for “{topic}”"}
        if fn == "CALLS" and topic:
            return {"cmd": f"CALLS FIND {topic}", "label": f"Search concall transcripts for “{topic}”"}
        if fn and not topic:
            return {"cmd": fn, "label": _FN_LABEL.get(fn, fn)}
    if len(raw) >= 3 and (not re.fullmatch(r"[A-Za-z0-9&-]{1,12}", raw) or not securities(raw, 1)):      # names nothing: search for it
        return {"cmd": f"FS {raw}", "label": f"Search every filing since 2020 for “{raw}”", "weak": True}
    return None


_FN_LABEL = {
    "CHAT": "ask anything", "PREP": "concall prep questions", "CCDIFF": "what changed between concalls",
    "INS": "insider trades", "ORD": "order wins and MoUs", "FUND": "fund raising and dilution", "INSIDER": "Insider trades, all companies",
    "ORDERS": "Order wins and MoUs", "FUNDING": "Fund raising and dilution", "US": "ADRs overnight and US FDA recalls",
    "BRKS": "All thesis breakers",
    "VBANDS": "Re-rating monitor",
    "MBUS": "Monthly updates feed",
    "GUIDE": "Guidance credibility",
    "SEASON": "Results season tools",
    "OWN": "Ownership moves, pledges, deals",
    "FLAGS": "Red flags monitor",
    "PEER": "peers this season",
    "BRK": "thesis breakers",
    "VBAND": "valuation band",
    "MBU": "monthly business updates",
    "FLAG": "red flags",
    "GUID": "guidance tracker",
    "SHP": "shareholding and deals",
    "RQ": "official quarterly results", "GP": "price chart", "FA": "financial statements and ratios", "RV": "valuation against peers",
    "DCF": "DCF valuation", "CN": "filings and news", "CC": "concall transcripts", "CACS": "dividends and corporate actions",
    "TA": "technical indicators", "TN": "thesis note", "NOTE": "your notes", "DES": "company description", "HP": "price history",
    "SEAG": "seasonality", "COMP": "beta and correlation", "MOST": "Gainers, losers and most active", "IMAP": "Sector heat map",
    "EQS": "Stock screener", "IPO": "SEBI offer documents", "W": "Your watchlist", "PORT": "Your portfolio", "ALRT": "Price alerts",
    "BRIEF": "Morning brief", "RSUM": "Results summaries", "EVTS": "Results and events calendar", "TG": "Telegram alerts",
    "WEI": "Indices and global cues", "RF": "Research funnel", "CALLS": "Concall calendar and transcript search", "XL": "Excel links",
    "HELP": "All functions", "RES": "Results cockpit", "N": "News wire", "CF": "Live exchange filings", "AI": "AI reading assistant",
}


def docs(q: str) -> dict:
    return _cached("docs", q, 45, lambda: _docs(q))


def _docs(q: str) -> dict:
    """Filings, news, offer documents and transcripts matching the text (or about the company it names)."""
    q = re.sub(r"\s+", " ", q.strip())
    out = {"filings": [], "news": [], "offers": [], "calls": [], "symbol": None}
    if len(q) < 3:
        return out
    r = resolve(q)
    co = (r or {}).get("sec")
    try:
        if co:
            out["symbol"] = co["symbol"]
            out["filings"] = filings.query([co["symbol"]], None, 5)["items"]
            key = re.sub(r"\b(limited|ltd|india|industries|company|corporation|the)\b", "", co["name"], flags=re.I).split()
            out["news"] = news.query("ALL", " ".join(key[:2]) or co["symbol"], None, 5)["items"] if key else []
        else:
            out["filings"] = filings.search(q, 5)["items"]
            out["news"] = news.query("ALL", q, None, 5)["items"]
    except Exception:
        pass
    try:
        out["offers"] = [{k: d.get(k) for k in ("id", "company", "doc_type", "date")} for d in drhp.search(co["name"].split()[0] if co else q, 3)["items"]]
    except Exception:
        pass
    try:
        hits = concalls.search(q, co["symbol"] if co else None, 3)["items"] if not co else concalls.library(co["symbol"]).get("items", [])[:3]
        out["calls"] = [{"symbol": h.get("symbol"), "published": h.get("published"), "link": h.get("link"),
                         "snippet": re.sub(r"\[\[|\]\]", "", (h.get("snippet") or "")).strip()[:140]} for h in hits]
    except Exception:
        pass
    return out


def omni(q: str) -> dict:
    hit = _cached("omni", q, 20, lambda: _omni(q))
    if any(x.get("last") is None for x in hit["securities"][:3]):
        _cache.pop(("omni", q.strip().lower()), None)
    return hit


def _omni(q: str) -> dict:
    t0 = time.perf_counter()
    r = resolve(q)
    secs = securities(q, 8)
    if not secs:
        words = [w for w in re.findall(r"[a-z0-9&.'-]+", q.lower()) if w not in FILLER and w not in _SEC and w not in _MKT and w not in PERIOD
                 and w not in ("vs", "versus", "compare", "alert", "above", "below", "add", "watch")]
        secs = securities(" ".join(words), 8) if words else []
    best_sym = ((r or {}).get("sec") or {}).get("symbol")
    if best_sym:
        secs = sorted(secs, key=lambda x: x["symbol"] != best_sym)
    return {"best": r, "securities": secs, "ms": round((time.perf_counter() - t0) * 1000)}
