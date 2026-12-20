"""Management changes: appointments, resignations and cessations of CEOs, MDs, CFOs, COOs, company secretaries,
directors and auditors, read straight from the filing headlines. A new CEO or CFO at one of your names goes to Telegram."""
import re
import time

from . import nse

ROLES = [   # (code, label, pattern) - first match wins, so the senior roles come first
    ("CEO", "MD / CEO", r"\b(managing director|m\.?d\.?\s*(&|and)\s*ceo|ceo|chief executive( officer)?|executive chairman|joint managing director)\b"),
    ("CFO", "CFO", r"\b(cfo|chief financial officer|finance director|director[- ]finance|group cfo)\b"),
    ("COO", "COO / President", r"\b(coo|chief operating officer|president|chief business officer|chief technology officer|cto)\b"),
    ("WTD", "Whole-time / executive director", r"\b(whole[- ]time director|executive director|wtd)\b"),
    ("CS", "Company secretary", r"\b(company secretary|compliance officer)\b"),
    ("AUD", "Auditor", r"\b(statutory auditors?|joint auditors?)\b"),
    ("ID", "Independent director", r"\bindependent director\b"),
    ("DIR", "Director", r"\b(non[- ]executive director|nominee director|additional director|director)\b"),
    ("KMP", "Senior management", r"\b(kmp|key managerial|senior management|smp|chief \w+ officer)\b"),
]
_ROLES = [(c, l, re.compile(p, re.I)) for c, l, p in ROLES]
SENIOR = {"CEO", "CFO", "COO", "WTD", "AUD"}
ACTION = re.compile(r"\b(re-?appointment|appointment|appointed|resignation|resigned|cessation|ceased|demise|retirement|retire[sd]?|"
                    r"change in (directors|management|kmp|auditors?)|redesignation|re-designation)\b", re.I)
SKIP = re.compile(r"secretarial auditor|internal auditor|cost auditor|tax auditor|scrutini[sz]er|registrar|investor relations|"
                  r"merchant banker|practi[cs]ing company secretary|valuer|debenture trustee|newspaper|postal ballot|e-?voting|"
                  r"agm|annual general meeting|trading window|esop|credit rating", re.I)
PERSON = re.compile(r"\b((?i:mr|ms|mrs|dr|shri|smt|miss)\.?\s+[A-Z][A-Za-z.]*(?:\s+[A-Z][A-Za-z.]*){0,4})")
GENERIC = re.compile(r"directors?/kmp|change in directors|change in management", re.I)
IN_OUT = re.compile(r"\b(re-?appointment|appointment|appointed|resignation|resigned|cessation|ceased|demise|retirement|retire[sd]?)\b", re.I)


def classify(summary: str) -> dict | None:
    s = re.sub(r"^BSE \d+ \| ", "", summary or "")
    if SKIP.search(s):
        return None
    a = IN_OUT.search(s) or ACTION.search(s)
    if not a:
        return None
    w = a.group(1).lower()
    action = "IN" if w.startswith(("appoint", "re-appoint", "reappoint")) else \
        "CHANGE" if w.startswith(("change", "redesig", "re-desig")) else "OUT"
    for code, label, rx in _ROLES:
        if rx.search(s):
            p = PERSON.search(s)
            person = re.sub(r"\s+(as|w\.?e\.?f|from|with|of|the|din)$", "", p.group(1).strip(), flags=re.I) if p else ""
            if not person and GENERIC.search(s) and not re.search(r"\b(cfo|ceo|managing director|chief)\b", s, re.I):
                return None                         # a bare heading; the detailed filing of the same event carries the facts
            return {"role": code, "role_label": label, "action": action, "person": person[:60]}
    return None


_memo: dict = {}


def query(days: int = 30, symbol: str | None = None, senior_only: bool = False) -> dict:
    k = (days, (symbol or "").upper(), senior_only)
    hit = _memo.get(k)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    out = _query(days, symbol, senior_only)
    _memo[k] = (time.time(), out)
    return out


def _query(days: int, symbol: str | None, senior_only: bool) -> dict:
    from . import notify
    watch = notify._watch()
    sql = ("SELECT symbol, company, summary, link, published FROM filings WHERE published >= date('now', ?) AND "
           "(lower(summary) LIKE '%appoint%' OR lower(summary) LIKE '%resign%' OR lower(summary) LIKE '%cessation%' OR lower(summary) LIKE '%ceased%' "
           "OR lower(summary) LIKE '%change in director%' OR lower(summary) LIKE '%change in management%' OR lower(summary) LIKE '%designation%' "
           "OR lower(summary) LIKE '%demise%' OR lower(summary) LIKE '%retire%')")
    args = [f"-{int(days)} day"]
    if symbol:
        sql += " AND symbol = ?"
        args.append(symbol.upper())
    seen, out = set(), []
    for sym, company, summary, link, published in nse.db.execute(sql + " ORDER BY published DESC LIMIT 5000", args).fetchall():
        c = classify(summary)
        if not c or (senior_only and c["role"] not in SENIOR):
            continue
        key = (sym or company, published[:10], c["role"], c["action"], c["person"].lower())
        if key in seen:
            continue
        seen.add(key)
        head = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", re.sub(r"^BSE \d+ \| ", "", summary or ""), flags=re.I)
        out.append({"symbol": sym, "company": company, "published": published, "link": link, "summary": head[:260],
                    "mine": sym in watch, "senior": c["role"] in SENIOR, **c})
    counts = {}
    for r in out:
        if r["action"] == "OUT" and r["senior"]:
            counts[r["symbol"] or r["company"]] = counts.get(r["symbol"] or r["company"], 0) + 1
    churn = sorted(([k, v] for k, v in counts.items() if v >= 2), key=lambda x: -x[1])[:20]
    return {"items": out, "churn": churn}


def on_filing(symbol, company, summary, published, link="", source="NSE") -> None:
    """A new CEO / MD / CFO appointed at one of your names (exits already come through red flags)."""
    from . import notify
    if symbol not in notify._watch():
        return
    c = classify(summary)
    if not c or c["role"] not in ("CEO", "CFO", "COO") or c["action"] != "IN":
        return
    key = f"mgmt:{symbol}:{published[:10]}:{c['role']}"
    if nse.cache_get(key, 7 * 86400) is not None:
        return
    nse.cache_put(key, time.time())
    head = re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", re.sub(r"^BSE \d+ \| ", "", summary or ""), flags=re.I)
    notify.send(f"<b>MANAGEMENT | {notify.h(symbol)}: new {notify.h(c['role_label'])}</b>\n{notify.h(head[:300])}"
                + (f'\n<a href="{notify.h(link)}">Open the filing</a>' if link else ""), html=True)
