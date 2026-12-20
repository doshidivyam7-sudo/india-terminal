"""Read a results statement straight from the PDF text, with no model.

A page that holds a profit-and-loss statement is found by its labels; each line's numbers are read in
column order; the column order is checked against the dates in the heading; and the figures must add up
(revenue + other income = total income, profit before tax - tax = net profit). Only a statement that
passes those checks is used. Anything else is left to the model.
"""
import re
from datetime import date

NUM = re.compile(r"\(?-?\d[\d,]*\.?\d*\)?")
UNITS = [(r"lakhs?|lacs?", 0.01, "Rs lakh"), (r"crores?|\bcr\b", 1.0, "Rs crore"), (r"millions?|\bmn\b", 0.1, "Rs million"),
         (r"billions?", 100.0, "Rs billion"), (r"thousands?|'000|000s", 1e-4, "Rs thousand")]
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
DATE = re.compile(r"(\d{1,2})\s*(?:st|nd|rd|th)?[\s./,-]+(\d{1,2}|[A-Za-z]{3,9})[\s./,'-]+(\d{4}|\d{2})\b")
DATE2 = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*(?:st|nd|rd|th)?,?\s+(\d{4})\b")

# label -> (pattern, words that must not be on the line)
LABELS = {
    "revenue": (r"(total\s+)?revenue\s+from\s+operations|income\s+from\s+operations|net\s+sales|sales\s*/\s*income\s+from\s+operations", r"other\s+operating|excise"),
    "other_income": (r"other\s+income", r"comprehensive|total|operating"),
    "total_income": (r"total\s+(income|revenue)", r"comprehensive|expenses"),
    "finance_costs": (r"finance\s+costs?|interest\s+(and\s+finance\s+)?(cost|expense)s?|finance\s+charges", r"income"),
    "depreciation": (r"depreciation", r"before"),
    "exceptional": (r"exceptional\s+items?", r"before|after|profit"),
    "pbt": (r"profit\s*/?\s*\(?\s*(?:loss)?\s*\)?\s*before\s+tax|profit\s+before\s+tax|\bpbt\b", r"exceptional|share\s+of|discontinu"),
    "pbt_pre": (r"before\s+exceptional", r"share\s+of"),
    "tax": (r"total\s+tax\s+expenses?|tax\s+expenses?", r"before|after|deferred|current|earlier|discontinu"),
    "pat": (r"(net\s+)?profit\s*/?\s*\(?\s*(?:loss)?\s*\)?\s*(?:for\s+(?:the\s+)?(?:period|quarter|year)|after\s+tax|from\s+continuing\s+operations\s+after\s+tax)", r"before|comprehensive|attributable|discontinu|share\s+of"),
    "eps": (r"\bbasic\b", r"weighted|shares\s+outstanding|number"),
}


def _num(tok: str):
    t = tok.strip()
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-")
    t = t.strip("()-").replace(",", "")
    if not t or t == ".":
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def _token(tok: str, dec2: bool):
    """One column's value. Repairs: a stray bracket or full stop, commas scanned as full stops, and (when the
    table is printed to two decimals) a number whose decimal point was lost."""
    t = tok.strip("|[]{}!:;'\"’‘“”*")
    neg = t.startswith("(") or t.endswith(")") or t.startswith("-")
    t = t.strip("()-").rstrip(".,")
    if not t or not re.fullmatch(r"\d[\d,.]*", t):
        return None
    if t.count(".") > 1:                                  # 2.106.42 -> 2,106.42
        head, _, tail = t.rpartition(".")
        t = head.replace(".", ",") + "." + tail
    if "." in t and len(t.rpartition(".")[2]) == 3 and "," not in t and dec2:
        t = t.replace(".", ",")                           # 6.692 in a two-decimal table is 6,692
    if dec2 and "." not in t:
        digits = t.replace(",", "")
        if len(digits) >= 3 and not re.fullmatch(r"\d{1,3}(,\d{2,3})+", t):
            t = digits[:-2] + "." + digits[-2:]           # 157040 -> 1570.40
    try:
        v = float(t.replace(",", ""))
    except ValueError:
        return None
    return -v if neg else v


def _numbers(text: str, dec2: bool = False) -> list:
    """The columns on the rest of a line, in order, stopping where the next label starts. A dash is nil;
    a token too garbled to read is None, so the columns after it stay in their places."""
    t = " " + text.replace("|", " ") + " "
    t = re.sub(r"\(\s*[\divxIVXl]+(?:\s*[-+±]\s*[\divxIVXl]+)+\s*[)}\]]", " ", t)     # (3-4), (I+II): how the line is derived
    t = re.sub(r"\b(?:note|refer)s?\s*(?:no\.?)?\s*\d+\b|\(\s*(?:refer\s+)?note[^)]*\)", " ", t, flags=re.I)
    t = re.sub(r"(?<=\d)\s*,\s*(?=\d{2,3}(?!\d))", ",", t)                          # 1,43, 105.99 -> 1,43,105.99
    t = re.sub(r"(?<=\d)\s*\.\s+(?=\d{1,2}(?!\d))", ".", t)                          # 1,02,533. 77 -> 1,02,533.77
    t = re.sub(r"(?<=\s)[-–—]+(?=\s)", " 0 ", t)
    out = []
    for tok in t.split():
        if not re.search(r"\d", tok):
            if out and re.search(r"[A-Za-z]{3,}", tok):
                break                                     # the next label on the same line
            continue
        if tok.endswith("%"):
            continue
        v = _token(tok, dec2)
        if v is not None:
            out.append(v)
        elif sum(c.isdigit() for c in tok) >= max(2, len(tok) * 0.5):
            out.append(None)                              # a number the scan garbled
    return out


def _dates(text: str) -> list[date]:
    out = []
    for m in DATE.finditer(text):
        d, mo, y = m.group(1), m.group(2), m.group(3)
        mon = int(mo) if mo.isdigit() else MONTHS.get(mo[:3].lower())
        yr = int(y) + (2000 if len(y) == 2 else 0)
        try:
            out.append((m.start(), date(yr, mon, int(d))))
        except (TypeError, ValueError):
            pass
    for m in DATE2.finditer(text):
        mon = MONTHS.get(m.group(1)[:3].lower())
        try:
            out.append((m.start(), date(int(m.group(3)), mon, int(m.group(2)))))
        except (TypeError, ValueError):
            pass
    return [d for _, d in sorted(out)]


def _months_apart(a: date, b: date) -> int:
    return (a.year - b.year) * 12 + a.month - b.month


def _quarter_cols(header: str, ncol: int = 0):
    """The period the statement is for. PDF text often scrambles the order of the heading dates, so they are
    used only as a set: which period ends are present tells quarterly from half-yearly. The columns themselves
    follow the layout SEBI prescribes: latest period, the one before it, the same period last year, then
    year-to-date and full-year columns. Returns (period end, columns, months in the period: 3 or 6)."""
    ds = {d for d in _dates(header) if d.month in (3, 6, 9, 12) and d.day >= 28}
    if len(ds) < 2:
        return None
    cur = max(ds)
    gaps = {_months_apart(cur, d) for d in ds}
    if 12 not in gaps:
        return None
    if 3 in gaps:
        return cur, [0, 1, 2], 3
    if 6 in gaps:
        return cur, [0, 1, 2], 6
    return None


def _unit(text: str) -> tuple[float, str]:
    m = re.search(r"\bin\s+(?:rs\.?|inr|₹|rupees)?\s*(lakhs?|lacs?|crores?|millions?|billions?|thousands?)\b|"
                  r"(?:₹|rs\.?|inr)\s*(?:in\s+)?(lakhs?|lacs?|crores?|millions?|thousands?)\b|\(\s*\S{0,3}\s*(lakhs?|lacs?|crores?|millions?)\s*\)", text, re.I)
    word = next((g for g in (m.groups() if m else ()) if g), "")
    for pat, f, name in UNITS:
        if word and re.fullmatch(pat, word, re.I):
            return f, name
    return 0.0, ""


def _close(a: float, b: float, tol: float = 0.012) -> bool:
    return abs(a - b) <= max(tol * max(abs(a), abs(b)), 0.06)


WHY = []


def _no(stage: int):
    WHY.append(stage)
    return None


def _statement(page: str) -> dict | None:
    """One profit-and-loss statement from one page of text, or None if it cannot be read with confidence."""
    low = page.lower()
    if not re.search(r"revenue\s+from\s+operations|income\s+from\s+operations", low) or "tax" not in low:
        return _no(1)
    if not re.search(r"quarter|three\s+months|half\s*-?\s*year|six\s+months", low):
        return _no(2)
    lines = [l.strip() for l in page.split("\n") if l.strip()]
    # is the table printed to two decimals? then a long number without a point has lost it in the scan
    plain = re.findall(r"(?<![\d.,])\d[\d,]*\.\d{2}(?![\d.])", page)
    whole = re.findall(r"(?<![\d.,])\d{1,3}(?:,\d{2,3})+(?![\d.,])", page)
    dec2 = len(plain) >= 25 and len(plain) > 4 * len(whole)
    found: dict[str, list[float]] = {}
    first_row = None
    for k, (pat, bad) in LABELS.items():
        rx, bx = re.compile(pat, re.I), re.compile(bad, re.I)
        best = None
        for i, line in enumerate(lines):
            m = rx.search(line)
            if not m or bx.search(line[: m.end() + 40]):
                continue
            nums = _numbers(line[m.end():], dec2)
            if len(nums) < 3:
                continue
            if k == "eps" and max(abs(n or 0) for n in nums[:3]) > 5000:
                continue
            total = line.lower().lstrip("ivx.() 0123456789").startswith("total")
            cand = (0 if (k == "revenue" and total) else 1, i, nums)
            if best is None or cand < best:
                best = cand
            if k != "revenue":
                break
        if best:
            found[k] = best[2]
            if k == "revenue":
                first_row = best[1]
    if "revenue" not in found or "pat" not in found:
        return _no(3)
    # every line of a statement has the same number of columns; a line with one more carries a note number in front
    counts = sorted(len(v) for v in found.values())
    ncol = counts[len(counts) // 2]
    if ncol < 3:
        return _no(4)
    for k, v in list(found.items()):
        if len(v) == ncol + 1 and v[0] is not None and float(v[0]).is_integer() and 0 < v[0] < 60:
            found[k] = v[1:]
        elif len(v) != ncol:
            if k in ("revenue", "pat"):
                return _no(5)
            found.pop(k)
    header = "\n".join(lines[max(0, (first_row or 0) - 14): first_row or 0]) or "\n".join(lines[:14])
    qc = _quarter_cols(header, ncol)
    months = 3
    if qc:
        cur, cols, months = qc
        # a September-quarter statement with six columns carries the half-year: it must equal the two quarters added up
        if months == 3 and cur.month == 9 and ncol == 6:
            for k in ("revenue", "pat"):
                v = found[k]
                if None in v[:4] or not _close(v[0] + v[1], v[3], 0.004):
                    return _no(11)
        if max(cols) >= ncol:
            return _no(6)
    else:
        cur, cols = None, [0, 1, 2]
    col = {k: [v[c] for c in cols] for k, v in found.items()}
    col = {k: v for k, v in col.items() if None not in v}
    if "revenue" not in col or "pat" not in col:
        return _no(7)
    if "pbt" not in col and "pbt_pre" in col and not any(col.get("exceptional", [0, 0, 0])):
        col["pbt"] = col["pbt_pre"]
    # the figures must add up, in every one of the three quarters
    checks = passed = 0
    if "other_income" in col and "total_income" in col:
        checks += 1
        passed += all(_close(col["revenue"][i] + col["other_income"][i], col["total_income"][i]) for i in range(3))
    if "pbt" in col and "tax" in col:
        checks += 1
        passed += all(_close(col["pbt"][i] - col["tax"][i], col["pat"][i], 0.02) for i in range(3))
    if not checks or passed < checks:
        return _no(8)
    if not qc:
        return _no(9)                           # the column dates could not be matched to the columns: leave it to the model
    factor, unit = _unit("\n".join(lines[: (first_row or 10) + 1])) if first_row is not None else (0.0, "")
    if not factor:
        factor, unit = _unit(page)
    if not factor:
        return _no(10)
    return {"col": col, "factor": factor, "unit": unit, "qe": cur, "months": months, "consolidated": None}


def parse(text: str) -> dict | None:
    """The best statement in the document (consolidated if there is one), in the shape rsum.compute() takes."""
    pages = re.split(r"(?=\[p\d+\] )", text)
    got = []
    last_basis = None
    for pg in pages:
        low = pg[:1500].lower()
        head = low[:700]
        if "consolidated" in head and "standalone" not in head:
            basis = "Consolidated"
        elif "standalone" in head and "consolidated" not in head:
            basis = "Standalone"
        else:
            basis = None
        st = _statement(pg)
        if not st:
            continue
        st["basis"] = basis or last_basis
        last_basis = st["basis"]
        m = re.match(r"\[(p\d+)\]", pg)
        st["page"] = m.group(1) if m else ""
        got.append(st)
    if not got:
        return None
    best = next((s for s in got if s["basis"] == "Consolidated"), None) or got[0]
    if best["basis"] is None:
        best["basis"] = "Consolidated" if "consolidated" in text[:20000].lower() and len(got) == 1 and "standalone" not in text[:20000].lower() else (
            "Standalone" if "consolidated" not in text[:20000].lower() else None)
    c = best["col"]
    raw = {"unit": best["unit"], "basis": best["basis"], "period": best["qe"].strftime("%d-%b-%Y") if best["qe"] else None, "page": best["page"],
           "months": best["months"]}
    for k in ("revenue", "other_income", "finance_costs", "depreciation", "exceptional", "pbt", "pat", "eps"):
        raw[k] = c.get(k)
    return raw
