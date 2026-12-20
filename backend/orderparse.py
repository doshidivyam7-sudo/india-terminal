"""Order-win and MoU reading with no database and no network: which filings are order wins or MoUs, the order's value
taken from the sentence that names it, and the Telegram message. Shared by the terminal (backend/orders.py,
backend/notify.py) and the GitHub alerts job (cloud/alerts.py), so both read filings the same way."""
import re

MOU_WORD = re.compile(r"memorandum of understanding|\bmou\b|strategic partnership agreement", re.I)
FIND_RX = re.compile(r"bagging|receiving of orders|receipt of order|letter of award|award of contract|order win|receives? (an )?order|"
                     r"secures? order|bags? order|work order", re.I)
AMOUNT = re.compile(r"(?:(?:rs\.?|inr|₹|rupees)\s*([\d,]+(?:\.\d+)?)\s*(crores?|cr\.?|lakhs?|lacs?|million|mn|billion|bn)?"
                    r"|(?:usd|us\$|\$)\s*([\d,]+(?:\.\d+)?)\s*(million|mn|billion|bn|thousand|k)?"
                    r"|([\d,]+(?:\.\d+)?)\s*(crores?|cr\.?)\b)", re.I)
NEAR = re.compile(r"order|contract|award|loa|letter of intent|worth|valu|consideration|work|purchase|supply|project", re.I)
NOT_ORDER = re.compile(r"turnover|revenue|net worth|paid[- ]up|share capital|market cap|profit|last year|previous year|total income|"
                       r"cumulative|order ?book|outstanding orders?|orders? (in hand|on hand|position)|unexecuted|total orders?|year ended|fy ?\d{2}|proceeds|issue price|offer price|\bipo\b|working capital|face value|"
                       r"premium of|per (equity )?share|preferential|warrant", re.I)
BOOK = re.compile(r"order ?book|outstanding orders?|orders? (in hand|on hand|position)|unexecuted orders?|total orders?|confirmed orders?|pending orders?", re.I)
# "orders" that are not business won: tax and court orders, penalties, show-cause notices
NOT_BUSINESS = re.compile(r"litigation|dispute|gst authorit|tax authorit|income tax|show cause|penalt|demand notice|tribunal|"
                          r"high court|supreme court|\bcourt\b|\bnclt\b|\bsebi order|adjudicat|assessment order|regulatory action", re.I)
USDINR = 93.0                                   # fallback only; callers pass the live rate when they know it


def kind_of(summary: str) -> str | None:
    """"MOU", "ORDER" or None for a filing's subject line."""
    s = summary or ""
    if NOT_BUSINESS.search(s[:400]):
        return None
    if MOU_WORD.search(s) and not re.search(r"bagging|receiving of orders|letter of award|work order", s, re.I):
        return "MOU"
    if FIND_RX.search(s):
        return "ORDER"
    return None


def to_cr(num: str, unit: str | None, usd: bool, rate: float = USDINR) -> float | None:
    if re.fullmatch(r"\d+(,\d+)*,\d{1,2}", num):      # "386,87" is a decimal comma: no grouping ends in two digits
        head, _, tail = num.rpartition(",")
        num = head.replace(",", "") + "." + tail
    try:
        v = float(num.replace(",", ""))
    except ValueError:
        return None
    u = (unit or "").lower()
    if usd:
        mult = 1e6 if u.startswith(("million", "mn")) else 1e9 if u.startswith(("billion", "bn")) else 1e3 if u.startswith(("thousand", "k")) else 1
        return v * mult * rate / 1e7
    if u.startswith(("crore", "cr")):
        return v
    if u.startswith(("lakh", "lac")):
        return v / 100
    if u.startswith(("million", "mn")):
        return v / 10
    if u.startswith(("billion", "bn")):
        return v * 100
    return v / 1e7 if v >= 1e5 else None          # a bare rupee figure


def order_value(text: str, rate: float = USDINR) -> tuple[float | None, str, str]:
    """(value in crore, note, the words it came from). The largest amount that sits in a sentence about the order."""
    best, snip, note = None, "", ""
    t = re.sub(r"\s+", " ", text)
    for m in AMOUNT.finditer(t):
        before = t[max(0, m.start() - 160): m.start()]
        after = t[m.end(): m.end() + 60]
        if not NEAR.search(before + after) or NOT_ORDER.search(before[-70:] + after[:30]):
            continue
        if BOOK.search(re.split(r"(?<=[a-z0-9])\.\s", before)[-1]):      # the order book, said earlier in the same sentence
            continue
        if m.group(1):
            v = to_cr(m.group(1), m.group(2), False, rate)
        elif m.group(3):
            v = to_cr(m.group(3), m.group(4), True, rate)
        else:
            v = to_cr(m.group(5), m.group(6), False, rate)
        if v is None or v <= 0.05 or v > 2_00_000:
            continue
        if best is None or v > best:
            best, snip = v, t[max(0, m.start() - 120): m.end() + 40].strip()
            note = f"US dollar amount converted at Rs {rate:.1f}" if m.group(3) else ""
    return (round(best, 2) if best else None), note, snip


def headline(summary: str) -> str:
    """The filing's subject without the exchange's boilerplate."""
    return re.sub(r"^.*?has informed the Exchange (about|regarding)\s*", "", re.sub(r"^BSE \d+ \| ", "", summary or ""), flags=re.I)[:250]


def h(text) -> str:
    """Escape for Telegram HTML."""
    return str(text if text is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def inr(v, d: int = 0) -> str:
    """Indian digit grouping: 1,23,456.7"""
    if v is None:
        return "-"
    neg, v = v < 0, abs(v)
    whole, frac = (f"{v:.{d}f}".split(".") + [""])[:2]
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    out = ",".join(groups + [tail]) if groups else tail
    return ("-" if neg else "") + out + (f".{frac}" if d else "")


def message(ev: dict, mine: bool = False) -> str:
    """The Telegram alert (HTML) for one order win or MoU."""
    who = ev.get("symbol") or ev.get("company") or ""
    kind = "MOU" if ev.get("kind") == "MOU" else "ORDER WIN"
    lines = [f"<b>{kind} | {h(who)}</b>" + (" (your name)" if mine else ""), h(ev.get("company") or "")]
    if ev.get("value_cr"):
        size = f"Value Rs {inr(ev['value_cr'], 1 if ev['value_cr'] < 100 else 0)} cr"
        if ev.get("ratio") is not None:
            size += f" = {ev['ratio']:.1f}% of annual revenue (Rs {inr(ev['ttm_rev_cr'])} cr, last four quarters)"
        lines.append(size + (f" ({h(ev['note'])})" if ev.get("note") else ""))
    else:
        lines.append("Value not stated in the filing")
    if ev.get("summary"):
        lines.append(h(ev["summary"][:220]))
    if ev.get("snippet"):
        lines.append(f"<i>{h(ev['snippet'][:220])}</i>")
    if ev.get("link"):
        lines.append(f'<a href="{h(ev["link"])}">Open the filing</a>')
    return "\n".join(lines)
