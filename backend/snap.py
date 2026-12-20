"""Tear sheet: one printable page on a company, built from everything the terminal holds, with an optional AI summary.
Opens in a browser tab; Print -> Save as PDF to keep or share it."""
import asyncio
import html
import re
import time

from . import nse

CSS = """
*{box-sizing:border-box} body{font:12.5px/1.45 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#111;margin:0;background:#fff}
.page{max-width:900px;margin:0 auto;padding:22px 26px} h1{font-size:22px;margin:0} h2{font-size:13px;text-transform:uppercase;letter-spacing:.06em;
color:#8a5a00;border-bottom:2px solid #f0a30a;padding-bottom:2px;margin:16px 0 6px} .sub{color:#555;margin:2px 0 10px}
.top{display:flex;justify-content:space-between;align-items:flex-end;gap:12px;border-bottom:3px solid #111;padding-bottom:8px}
.px{font-size:22px;font-weight:700;text-align:right} .up{color:#0a7a3f} .dn{color:#c0262d} .dim{color:#666}
table{border-collapse:collapse;width:100%;margin:2px 0} th,td{padding:3px 6px;border-bottom:1px solid #e3e3e3;text-align:right;vertical-align:top}
th{background:#f6f6f6;font-weight:600} td.l,th.l{text-align:left} .grid{display:grid;grid-template-columns:1fr 1fr;gap:0 22px}
ul{margin:4px 0 0 18px;padding:0} li{margin:2px 0} .tag{display:inline-block;padding:0 6px;border-radius:3px;font-size:11px;font-weight:700;color:#fff}
.HIGH{background:#c0262d} .MED{background:#c98a00} .GOOD{background:#0a7a3f} .ai{background:#fffaf0;border-left:3px solid #f0a30a;padding:8px 12px}
.foot{margin-top:18px;color:#777;font-size:11px;border-top:1px solid #ddd;padding-top:6px} .noprint{margin:10px 0}
button{font:inherit;padding:5px 12px;cursor:pointer} @media print{.noprint{display:none} .page{padding:0} h2{break-after:avoid} table{break-inside:avoid}}
"""


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _n(v, d=1):
    return "-" if v is None else f"{v:,.{d}f}"


def _p(v, d=1):
    if v is None:
        return "-"
    return f'<span class="{"up" if v > 0 else "dn" if v < 0 else ""}">{v:+.{d}f}%</span>'


def build(sym: str, ai_text: str | None = None) -> str:
    from . import filings, guidance, holdings, insider, orders, react, redflags, results, universe, valuation
    from .notify import fq
    sym = sym.upper()
    name = dict(universe.master).get(sym) or (universe.members.get(sym) or {}).get("name", sym)
    ind = (universe.members.get(sym) or {}).get("industry", "")
    q = react.quote(sym) or {}
    row = next((r for r in universe.rows() if r["symbol"] == sym), {})
    last, chg = q.get("last") or row.get("last"), q.get("chg") if q.get("chg") is not None else row.get("chg")
    parts = [f"""<div class="top"><div><h1>{_e(name)}</h1><div class="sub">NSE: {_e(sym)}{' · ' + _e(ind) if ind else ''}{' · ' + _e(row.get('idx')) if row.get('idx') else ''}</div></div>
<div class="px">{('Rs ' + _n(last, 2)) if last else ''}<div style="font-size:13px">{_p(chg, 2) if chg is not None else ''} day{(' · 1Y ' + _p(row.get('r1y'))) if row.get('r1y') is not None else ''}</div></div></div>"""]
    stats = []
    for label, key, fmt in (("Market cap (Rs cr)", "mcap", lambda v: _n(v / 1e7, 0)), ("P/E", "pe", lambda v: _n(v, 1)), ("P/B", "pb", lambda v: _n(v, 1)),
                            ("ROE", "roe", lambda v: _n(v * 100, 1) + "%"), ("52-week range", None, None)):
        if key and row.get(key) is not None:
            stats.append(f"<td class='l dim'>{label}</td><td>{fmt(row[key])}</td>")
    if row.get("lo52") and row.get("hi52"):
        stats.append(f"<td class='l dim'>52-week range</td><td>{_n(row['lo52'], 0)} - {_n(row['hi52'], 0)}</td>")
    if stats:
        parts.append("<table style='margin-top:8px'><tr>" + "".join(stats) + "</tr></table>")
    if ai_text:
        body = _e(ai_text)
        body = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", body).replace("【", "[").replace("】", "]")
        body = re.sub(r"^\s*[-*•]\s+(.+)$", r"<li>\1</li>", body, flags=re.M)
        body = re.sub(r"(<li>.*?</li>\s*)+", lambda m: "<ul>" + m.group(0) + "</ul>", body, flags=re.S).replace("\n", " ")
        parts.append(f"<h2>Summary</h2><div class='ai'>{body}<div class='dim' style='margin-top:4px;font-size:11px'>Written by AI from the data below. Check figures before relying on them.</div></div>")
    basis, rows = results._rows(sym, None)
    if rows:
        rows = rows[-6:]
        bank = rows[-1].get("bank")
        rk = "nii" if bank else "revenue"
        hdr = "".join(f"<th>{_e(fq(r['qe']))}</th>" for r in rows)
        lines = [(("NII" if bank else "Revenue") + " (Rs cr)", [_n(r.get(rk), 0) for r in rows]), ("  YoY", [_p(r.get(rk + "_yoy")) for r in rows])]
        if not bank:
            lines.append(("EBITDA margin", [(_n(r.get("ebitda_m")) + "%") if r.get("ebitda_m") is not None else "-" for r in rows]))
        lines += [("PAT (Rs cr)", [_n(r.get("pat"), 0) for r in rows]), ("  YoY", [_p(r.get("pat_yoy")) for r in rows]), ("EPS (Rs)", [_n(r.get("eps"), 2) for r in rows])]
        parts.append(f"<h2>Quarterly results <span class='dim' style='text-transform:none'>({_e(basis)}, filed with NSE)</span></h2><table><tr><th class='l'></th>{hdr}</tr>"
                     + "".join(f"<tr><td class='l'>{_e(l)}</td>" + "".join(f"<td>{v}</td>" for v in vals) + "</tr>" for l, vals in lines) + "</table>")
    left, right = [], []
    try:
        ch = holdings.change(sym)
        if ch:
            cells = "".join(f"<tr><td class='l'>{lab}</td><td>{_n(ch.get(k), 2)}%</td><td>{_p(ch.get(k + '_chg'), 2).replace('%', 'pp')}</td></tr>"
                            for k, lab in (("promoter", "Promoters"), ("fpi", "FPIs"), ("dii", "DIIs"), ("mf", "Mutual funds"), ("retail", "Retail")) if ch.get(k) is not None)
            pl = holdings.pledges(sym)
            pledge = f"<div class='dim'>Promoter shares pledged: {pl[0]['pledged_pct_of_promoter']}% ({_e(pl[0]['asof'])})</div>" if pl and pl[0].get("pledged_pct_of_promoter") else ""
            left.append(f"<h2>Shareholding <span class='dim' style='text-transform:none'>(quarter to {_e(ch['qe'])})</span></h2><table><tr><th class='l'></th><th>Stake</th><th>QoQ</th></tr>{cells}</table>{pledge}")
    except Exception:
        pass
    try:
        b = valuation._memo.get(sym, (0, {}))[1]
        if b.get("ok"):
            left.append(f"<h2>Valuation band</h2><div>P/E <b>{b['pe']}x</b> on trailing EPS: {b['percentile']}th percentile of its own {b['years']}-year range "
                        f"(low {b['min']}x, median {b['median']}x, high {b['max']}x).</div>")
    except Exception:
        pass
    try:
        g = guidance.company(sym)
        if g["items"]:
            rec = g["record"]
            items = "".join(f"<li>{_e(i['call_date'][:10])}: {_e(i['metric_label'])} {_e(i['low'])}{('-' + _e(i['high'])) if i['high'] != i['low'] else ''}{_e(i['unit'])} for {_e(i['period'])} <span class='dim'>({_e(i['verdict'])})</span></li>" for i in g["items"][:6])
            right.append(f"<h2>Management guidance</h2>{'<div>Credibility <b>' + str(rec['credibility']) + '%</b> on ' + str(rec['scored']) + ' scored promises</div>' if rec.get('credibility') is not None else ''}<ul>{items}</ul>")
    except Exception:
        pass
    try:
        od = [o for o in orders.company(sym) if o.get("value_cr")][:5]
        if od:
            right.append("<h2>Order wins and MoUs (60 days)</h2><ul>" + "".join(
                f"<li>{_e(o['filed'][:10])}: Rs {_n(o['value_cr'], 0)} cr{(' (' + str(o['ratio']) + '% of revenue)') if o.get('ratio') else ''}</li>" for o in od) + "</ul>")
    except Exception:
        pass
    try:
        ins = [i for i in insider.company(sym) if i.get("value_cr")][:5]
        if ins:
            right.append("<h2>Insider trades</h2><ul>" + "".join(
                f"<li>{_e(i['disclosed'][:10])}: {_e(i['person'][:36])} ({_e(i['category'])}) {_e(i['dir'])} Rs {_n(i['value_cr'], 2)} cr</li>" for i in ins) + "</ul>")
    except Exception:
        pass
    if left or right:
        parts.append(f"<div class='grid'><div>{''.join(left)}</div><div>{''.join(right)}</div></div>")
    try:
        fl = redflags.query(sym, 3650)["items"][:6]
        if fl:
            parts.append("<h2>Governance red flags</h2><table>" + "".join(
                f"<tr><td class='l' style='width:90px'>{_e(f['published'][:10])}</td><td class='l' style='width:60px'><span class='tag {_e(f['severity'])}'>{_e(f['severity'])}</span></td>"
                f"<td class='l'>{_e(f['label'])}<span class='dim'> - {_e(f['detail'][:110])}</span></td></tr>" for f in fl) + "</table>")
    except Exception:
        pass
    try:
        fs = filings.query([sym], None, 8)["items"]
        if fs:
            parts.append("<h2>Latest filings</h2><table>" + "".join(
                f"<tr><td class='l' style='width:90px'>{_e(f['published'][:10])}</td><td class='l'>{_e(re.sub(r'^.*?has informed the Exchange (about|regarding)\\s*', '', f['summary'] or '')[:140])}</td></tr>" for f in fs) + "</table>")
    except Exception:
        pass
    parts.append(f"<div class='foot'>India Terminal · prepared {time.strftime('%d %b %Y %H:%M')} from exchange filings, NSE results and market data. "
                 "Research notes for personal use, not investment advice.</div>")
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{_e(sym)} tear sheet</title><style>{CSS}</style></head><body><div class='page'>"
            "<div class='noprint'><button onclick='window.print()'>Print / Save as PDF</button> "
            f"<a href='?ai=1'>Add an AI summary</a></div>" + "".join(parts) + "</div></body></html>")


async def page(sym: str, with_ai: bool) -> str:
    from . import results
    try:                                            # small companies: fetch their filed results the first time
        await asyncio.wait_for(results.ensure_history(sym.upper()), 15)
    except Exception:
        pass
    from . import react
    if not react.quote(sym.upper()):                # outside the live price list: fetch this one price now
        react.want(sym.upper())
        try:
            got = await asyncio.wait_for(asyncio.to_thread(react._download, [sym.upper()]), 15)
            react._bars.update(got)
        except Exception:
            pass
    text = None
    if with_ai:
        from . import ai, copilot
        jid = copilot.start("CHAT", sym, "Write a five-bullet summary for an equity analyst: business momentum from the results, "
                                         "what management guided and whether it delivered, ownership and governance signals, valuation, and the key "
                                         "risk. One line each, with figures.")
        t0 = time.time()
        while ai.JOBS[jid]["state"] == "running" and time.time() - t0 < 60:
            await asyncio.sleep(0.5)
        j = ai.JOBS[jid]
        text = j["answer"] if j["state"] == "done" else None
    return await asyncio.to_thread(build, sym, text)
