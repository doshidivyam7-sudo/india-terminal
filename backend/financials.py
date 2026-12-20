"""Detailed financial statements, ratios and quarterly trend from Yahoo Finance.

Each statement is described by a spec: section headers ("#", title) and line
items (label, Yahoo row or alternatives, unit, indent level, bold, flag).
Lines Yahoo does not report for a company are dropped, so banks and
manufacturers each get the lines that apply to them.
Units: "cr" = currency, shown in crore (or millions for non-INR reporters);
"sh" = share counts in crore; "raw" = as reported (per-share); "pct", "x", "days".
Flags: "L" = lenders only, "N" = non-lenders only.
"""
import yfinance as yf

from .yahoo import CRORE, YahooError, _f, cached, to_y

INCOME = [
    ("#", "Net interest income"),
    ("Interest income", "Interest Income", "cr", 1, 0, "L"),
    ("Interest expense", "Interest Expense", "cr", 1, 0, "L"),
    ("Net interest income", "Net Interest Income", "cr", 0, 1, "L"),
    ("#", "Revenue"),
    ("Revenue", "Total Revenue", "cr", 0, 1),
    ("Operating revenue", "Operating Revenue", "cr", 1, 0),
    ("Cost of revenue", "Cost Of Revenue", "cr", 1, 0),
    ("Gross profit", "Gross Profit", "cr", 0, 1),
    ("#", "Operating expenses"),
    ("Employee cost", "Salaries And Wages", "cr", 1, 0),
    ("Selling, general and admin", "Selling General And Administration", "cr", 1, 0),
    ("Selling and marketing", "Selling And Marketing Expense", "cr", 2, 0),
    ("General and administrative", "General And Administrative Expense", "cr", 2, 0),
    ("Rent", "Rent And Landing Fees", "cr", 2, 0),
    ("Research and development", "Research And Development", "cr", 1, 0),
    ("Occupancy and equipment", "Occupancy And Equipment", "cr", 1, 0),
    ("Insurance and claims", "Insurance And Claims", "cr", 1, 0),
    ("Depreciation and amortisation", "Depreciation And Amortization In Income Statement", "cr", 1, 0),
    ("Other operating expenses", ("Other Operating Expenses", "Other Non Interest Expense"), "cr", 1, 0),
    ("Total operating expenses", "Operating Expense", "cr", 0, 0),
    ("Total expenses", "Total Expenses", "cr", 0, 0),
    ("#", "Profit"),
    ("Operating profit", "Operating Income", "cr", 0, 1),
    ("EBITDA", "EBITDA", "cr", 0, 1),
    ("Normalised EBITDA", "Normalized EBITDA", "cr", 1, 0),
    ("Depreciation", "Reconciled Depreciation", "cr", 1, 0),
    ("EBIT", "EBIT", "cr", 0, 1),
    ("Interest expense", "Interest Expense", "cr", 1, 0, "N"),
    ("Interest income", ("Interest Income", "Interest Income Non Operating"), "cr", 1, 0, "N"),
    ("Gain on sale of securities", "Gain On Sale Of Security", "cr", 1, 0),
    ("Other non-operating income", "Other Non Operating Income Expenses", "cr", 1, 0),
    ("Exceptional items", "Special Income Charges", "cr", 1, 0),
    ("Profit before tax", "Pretax Income", "cr", 0, 1),
    ("Tax", "Tax Provision", "cr", 1, 0),
    ("Profit after tax, incl. minorities", "Net Income Including Noncontrolling Interests", "cr", 0, 0),
    ("Minority interest", "Minority Interests", "cr", 1, 0),
    ("Net profit", "Net Income", "cr", 0, 1),
    ("Normalised net profit", "Normalized Income", "cr", 1, 0),
    ("#", "Per share"),
    ("Basic EPS", "Basic EPS", "raw", 0, 0),
    ("Diluted EPS", "Diluted EPS", "raw", 0, 1),
    ("Diluted shares (Cr)", "Diluted Average Shares", "sh", 0, 0),
]

BALANCE = [
    ("#", "Equity"),
    ("Share capital", "Capital Stock", "cr", 1, 0),
    ("Share premium", "Additional Paid In Capital", "cr", 1, 0),
    ("Retained earnings", "Retained Earnings", "cr", 1, 0),
    ("Other equity", "Other Equity Interest", "cr", 1, 0),
    ("Shareholders' equity", "Stockholders Equity", "cr", 0, 1),
    ("Minority interest", "Minority Interest", "cr", 1, 0),
    ("Total equity", "Total Equity Gross Minority Interest", "cr", 0, 0),
    ("#", "Non-current liabilities"),
    ("Long-term debt", "Long Term Debt", "cr", 1, 0),
    ("Lease liabilities, long-term", "Long Term Capital Lease Obligation", "cr", 1, 0),
    ("Deferred tax liabilities", "Non Current Deferred Taxes Liabilities", "cr", 1, 0),
    ("Long-term provisions", "Long Term Provisions", "cr", 1, 0),
    ("Employee benefit obligations", "Non Current Pension And Other Postretirement Benefit Plans", "cr", 1, 0),
    ("Deferred revenue, long-term", "Non Current Deferred Revenue", "cr", 1, 0),
    ("Other non-current liabilities", "Other Non Current Liabilities", "cr", 1, 0),
    ("Total non-current liabilities", "Total Non Current Liabilities Net Minority Interest", "cr", 0, 1),
    ("#", "Current liabilities"),
    ("Short-term debt", "Current Debt", "cr", 1, 0),
    ("Lease liabilities, current", "Current Capital Lease Obligation", "cr", 1, 0),
    ("Trade payables", "Accounts Payable", "cr", 1, 0),
    ("Other payables", "Other Payable", "cr", 1, 0),
    ("Tax payable", "Total Tax Payable", "cr", 1, 0),
    ("Dividends payable", "Dividends Payable", "cr", 1, 0),
    ("Current provisions", "Current Provisions", "cr", 1, 0),
    ("Other current liabilities", "Other Current Liabilities", "cr", 1, 0),
    ("Total current liabilities", "Current Liabilities", "cr", 0, 1),
    ("Total liabilities", "Total Liabilities Net Minority Interest", "cr", 0, 1),
    ("#", "Non-current assets"),
    ("Gross block", "Gross PPE", "cr", 1, 0),
    ("Land", "Land And Improvements", "cr", 2, 0),
    ("Buildings", "Buildings And Improvements", "cr", 2, 0),
    ("Plant and equipment", "Machinery Furniture Equipment", "cr", 2, 0),
    ("Other fixed assets", "Other Properties", "cr", 2, 0),
    ("Capital work in progress", "Construction In Progress", "cr", 2, 0),
    ("Accumulated depreciation", "Accumulated Depreciation", "cr", 1, 0),
    ("Net fixed assets", "Net PPE", "cr", 0, 1),
    ("Goodwill", "Goodwill", "cr", 1, 0),
    ("Other intangibles", "Other Intangible Assets", "cr", 1, 0),
    ("Loans and advances", "Net Loan", "cr", 1, 0),
    ("Long-term investments", ("Investmentin Financial Assets", "Investments And Advances"), "cr", 1, 0),
    ("Investments in associates and JVs", "Long Term Equity Investment", "cr", 1, 0),
    ("Deferred tax assets", "Non Current Deferred Taxes Assets", "cr", 1, 0),
    ("Other non-current assets", "Other Non Current Assets", "cr", 1, 0),
    ("Total non-current assets", "Total Non Current Assets", "cr", 0, 1),
    ("#", "Current assets"),
    ("Inventory", "Inventory", "cr", 1, 0),
    ("Raw materials", "Raw Materials", "cr", 2, 0),
    ("Work in progress", "Work In Process", "cr", 2, 0),
    ("Finished goods", "Finished Goods", "cr", 2, 0),
    ("Trade receivables", "Accounts Receivable", "cr", 1, 0),
    ("Other receivables", "Other Receivables", "cr", 1, 0),
    ("Cash and equivalents", "Cash And Cash Equivalents", "cr", 1, 0),
    ("Short-term investments", "Other Short Term Investments", "cr", 1, 0),
    ("Prepaid expenses", "Prepaid Assets", "cr", 1, 0),
    ("Other current assets", "Other Current Assets", "cr", 1, 0),
    ("Total current assets", "Current Assets", "cr", 0, 1),
    ("Total assets", "Total Assets", "cr", 0, 1),
    ("#", "Capital structure"),
    ("Total debt", "Total Debt", "cr", 0, 1),
    ("Net debt", "Net Debt", "cr", 0, 0),
    ("Working capital", "Working Capital", "cr", 0, 0),
    ("Invested capital", "Invested Capital", "cr", 0, 0),
    ("Tangible book value", "Tangible Book Value", "cr", 0, 0),
    ("Shares outstanding (Cr)", "Ordinary Shares Number", "sh", 0, 0),
]

CASHFLOW = [
    ("#", "Operating activities"),
    ("Net profit", "Net Income From Continuing Operations", "cr", 1, 0),
    ("Depreciation and amortisation", "Depreciation And Amortization", "cr", 1, 0),
    ("Deferred tax", "Deferred Tax", "cr", 1, 0),
    ("Provisions and write-offs", "Provisionand Write Offof Assets", "cr", 1, 0),
    ("Other non-cash items", "Other Non Cash Items", "cr", 1, 0),
    ("Change in working capital", "Change In Working Capital", "cr", 1, 0),
    ("Receivables", "Change In Receivables", "cr", 2, 0),
    ("Inventory", "Change In Inventory", "cr", 2, 0),
    ("Payables", "Change In Payable", "cr", 2, 0),
    ("Other working capital", "Change In Other Working Capital", "cr", 2, 0),
    ("Taxes paid", "Taxes Refund Paid", "cr", 1, 0),
    ("Cash from operations", "Operating Cash Flow", "cr", 0, 1),
    ("#", "Investing activities"),
    ("Purchase of fixed assets", "Purchase Of PPE", "cr", 1, 0),
    ("Sale of fixed assets", "Sale Of PPE", "cr", 1, 0),
    ("Purchase of investments", "Purchase Of Investment", "cr", 1, 0),
    ("Sale of investments", "Sale Of Investment", "cr", 1, 0),
    ("Acquisitions and disposals", "Net Business Purchase And Sale", "cr", 1, 0),
    ("Interest received", "Interest Received Cfi", "cr", 1, 0),
    ("Dividends received", "Dividends Received Cfi", "cr", 1, 0),
    ("Other investing", "Net Other Investing Changes", "cr", 1, 0),
    ("Cash from investing", "Investing Cash Flow", "cr", 0, 1),
    ("#", "Financing activities"),
    ("Debt raised", "Issuance Of Debt", "cr", 1, 0),
    ("Debt repaid", "Repayment Of Debt", "cr", 1, 0),
    ("Equity raised", "Issuance Of Capital Stock", "cr", 1, 0),
    ("Buybacks", "Repurchase Of Capital Stock", "cr", 1, 0),
    ("Dividends paid", "Cash Dividends Paid", "cr", 1, 0),
    ("Interest paid", "Interest Paid Cff", "cr", 1, 0),
    ("Other financing", "Net Other Financing Charges", "cr", 1, 0),
    ("Cash from financing", "Financing Cash Flow", "cr", 0, 1),
    ("#", "Cash position"),
    ("Net change in cash", "Changes In Cash", "cr", 0, 0),
    ("Opening cash", "Beginning Cash Position", "cr", 0, 0),
    ("Closing cash", "End Cash Position", "cr", 0, 1),
    ("#", "Free cash flow"),
    ("Capital expenditure", "Capital Expenditure", "cr", 0, 0),
    ("Free cash flow", "Free Cash Flow", "cr", 0, 1),
]

QUARTERLY = [r for r in INCOME if r[0] != "#" and r[0] in (
    "Interest income", "Net interest income", "Revenue", "Cost of revenue", "Gross profit",
    "Total operating expenses", "Operating profit", "EBITDA", "Depreciation", "EBIT", "Interest expense",
    "Other non-operating income", "Exceptional items", "Profit before tax", "Tax", "Net profit", "Diluted EPS")]


TTM_LINES = {
    "Revenue", "Net interest income", "EBITDA", "Depreciation", "EBIT", "Interest expense", "Profit before tax",
    "Tax", "Net profit", "Diluted EPS", "EBITDA margin %", "EBIT margin %", "PBT margin %", "Net margin %", "Tax rate %",
}


def _vals(df, key, cols):
    if df is None or df.empty or key not in df.index:
        return [None] * len(cols)
    return [_f(df.at[key, c]) if c in df.columns else None for c in cols]


def _div(a, b, mult=1.0, digits=1):
    return [round(x / y * mult, digits) if x is not None and y else None for x, y in zip(a, b)]


def _growth(v):
    return [None] + [round((b / a - 1) * 100, 1) if a and b is not None and a > 0 else None
                     for a, b in zip(v, v[1:])]


def _d(label, unit, values, level=0, bold=0):
    """A derived row, or None when it carries no information."""
    if not any(v for v in values):
        return None
    return {"label": label, "unit": unit, "level": level, "bold": bool(bold), "values": values}


def _head(title):
    return {"head": True, "label": title}


def _build(spec, get, scale, lender):
    rows, pending = [], None
    for item in spec:
        if item[0] == "#":
            pending = _head(item[1])
            continue
        label, keys, unit, level, bold = item[:5]
        flag = item[5] if len(item) > 5 else None
        if (flag == "L" and not lender) or (flag == "N" and lender):
            continue
        vals = None
        for key in ([keys] if isinstance(keys, str) else keys):
            v = get(key)
            if any(v):
                vals = v
                break
        if vals is None:
            continue
        if pending:
            rows.append(pending)
            pending = None
        div = scale if unit == "cr" else CRORE if unit == "sh" else 1
        rows.append({"label": label, "unit": unit, "level": level, "bold": bool(bold),
                     "values": [None if x is None else round(x / div, 2) for x in vals]})
    return rows


def _section(title, rows):
    rows = [r for r in rows if r]
    return [_head(title)] + rows if rows else []


def _income_analysis(g, growth=True):
    rev, ni = g("Total Revenue"), g("Net Income")
    out = [
        _d("Gross margin %", "pct", _div(g("Gross Profit"), rev, 100)),
        _d("EBITDA margin %", "pct", _div(g("EBITDA"), rev, 100)),
        _d("EBIT margin %", "pct", _div(g("EBIT"), rev, 100)),
        _d("PBT margin %", "pct", _div(g("Pretax Income"), rev, 100)),
        _d("Net margin %", "pct", _div(ni, rev, 100)),
        _d("Tax rate %", "pct", _div(g("Tax Provision"), g("Pretax Income"), 100)),
    ]
    if growth:
        out += [
            _d("Revenue growth %", "pct", _growth(rev)), _d("EBITDA growth %", "pct", _growth(g("EBITDA"))),
            _d("Net profit growth %", "pct", _growth(ni)), _d("EPS growth %", "pct", _growth(g("Diluted EPS"))),
        ]
    return _section("Margins and growth", out)


def _financials(symbol: str) -> dict:
    t = yf.Ticker(to_y(symbol))
    inc, bal, cf, qinc = t.income_stmt, t.balance_sheet, t.cashflow, t.quarterly_income_stmt
    if (inc is None or inc.empty) and (bal is None or bal.empty):
        raise YahooError(f"No financial statements found for {symbol}")
    currency = (t.info or {}).get("financialCurrency") or "INR"
    scale, unit_label = (CRORE, "INR Cr") if currency == "INR" else (1e6, f"{currency} mn")
    lender = "EBITDA" not in inc.index

    cols = sorted(set(inc.columns) | set(bal.columns) | set(cf.columns))
    cols = [c for c in cols if any(
        _f(df.at[k, c]) is not None for df, k in ((inc, "Total Revenue"), (bal, "Total Assets"))
        if df is not None and k in df.index and c in df.columns)][-5:]
    gi, gb, gc = (lambda k: _vals(inc, k, cols)), (lambda k: _vals(bal, k, cols)), (lambda k: _vals(cf, k, cols))

    rev, ebitda, ebit, ni = gi("Total Revenue"), gi("EBITDA"), gi("EBIT"), gi("Net Income")
    pbt, tax, interest, cogs = gi("Pretax Income"), gi("Tax Provision"), gi("Interest Expense"), gi("Cost Of Revenue")
    eps, shares = gi("Diluted EPS"), gb("Ordinary Shares Number")
    eq, debt, netdebt, assets = gb("Stockholders Equity"), gb("Total Debt"), gb("Net Debt"), gb("Total Assets")
    ar, inv, ap, ppe = gb("Accounts Receivable"), gb("Inventory"), gb("Accounts Payable"), gb("Net PPE")
    ca, cl, wc, ic = gb("Current Assets"), gb("Current Liabilities"), gb("Working Capital"), gb("Invested Capital")
    cfo, capex, fcf, divs = gc("Operating Cash Flow"), gc("Capital Expenditure"), gc("Free Cash Flow"), gc("Cash Dividends Paid")
    absv = lambda v: [None if x is None else abs(x) for x in v]
    avg = lambda v: [v[i] if i == 0 or v[i - 1] is None or v[i] is None else (v[i] + v[i - 1]) / 2 for i in range(len(v))]
    capital = [None if e is None else e + (d or 0) for e, d in zip(eq, debt)]
    cost = [c if c else r for c, r in zip(cogs, rev)]
    nopat = [None if e is None else e * (1 - (tx / p if tx is not None and p else 0.25)) for e, tx, p in zip(ebit, tax, pbt)]
    rec_d, inv_d, pay_d = _div(ar, rev, 365, 0), _div(inv, cost, 365, 0), _div(ap, cost, 365, 0)
    ccc = [None if r is None else round(r + (i or 0) - (p or 0)) for r, i, p in zip(rec_d, inv_d, pay_d)]
    per_share = lambda v: [round(x / s, 2) if x is not None and s else None for x, s in zip(v, shares)]

    ratios = (
        _section("Growth", [
            _d("Revenue growth %", "pct", _growth(rev)), _d("EBITDA growth %", "pct", _growth(ebitda)),
            _d("Net profit growth %", "pct", _growth(ni)), _d("EPS growth %", "pct", _growth(eps)),
            _d("Total assets growth %", "pct", _growth(assets)), _d("Equity growth %", "pct", _growth(eq)),
        ]) + _section("Margins", [
            _d("Gross margin %", "pct", _div(gi("Gross Profit"), rev, 100)),
            _d("EBITDA margin %", "pct", _div(ebitda, rev, 100)), _d("EBIT margin %", "pct", _div(ebit, rev, 100)),
            _d("PBT margin %", "pct", _div(pbt, rev, 100)), _d("Net margin %", "pct", _div(ni, rev, 100)),
            _d("Tax rate %", "pct", _div(tax, pbt, 100)),
        ]) + _section("Returns", [
            _d("ROE % (avg equity)", "pct", _div(ni, avg(eq), 100), bold=1),
            _d("ROCE % (EBIT / equity + debt)", "pct", _div(ebit, capital, 100), bold=1),
            _d("ROIC % (NOPAT / invested capital)", "pct", _div(nopat, ic, 100)),
            _d("ROA % (avg assets)", "pct", _div(ni, avg(assets), 100)),
        ]) + _section("DuPont: ROE = margin x turnover x leverage", [
            _d("Net margin %", "pct", _div(ni, rev, 100)), _d("Asset turnover (x)", "x", _div(rev, assets, 1, 2)),
            _d("Equity multiplier (x)", "x", _div(assets, eq, 1, 2)),
        ]) + _section("Leverage and liquidity", [
            _d("Debt / equity (x)", "x", _div(debt, eq, 1, 2)), _d("Net debt / equity (x)", "x", _div(netdebt, eq, 1, 2)),
            _d("Net debt / EBITDA (x)", "x", _div(netdebt, ebitda, 1, 2)),
            _d("Interest cover (x)", "x", _div(ebit, absv(interest), 1, 1)), _d("Current ratio (x)", "x", _div(ca, cl, 1, 2)),
        ]) + _section("Efficiency", [
            _d("Receivable days", "days", rec_d), _d("Inventory days", "days", inv_d), _d("Payable days", "days", pay_d),
            _d("Cash conversion cycle (days)", "days", ccc, bold=1),
            _d("Working capital % of sales", "pct", _div(wc, rev, 100)),
            _d("Fixed asset turnover (x)", "x", _div(rev, ppe, 1, 2)),
        ]) + _section("Cash flow quality", [
            _d("CFO / EBITDA %", "pct", _div(cfo, ebitda, 100, 0)), _d("CFO / net profit %", "pct", _div(cfo, ni, 100, 0)),
            _d("FCF / net profit %", "pct", _div(fcf, ni, 100, 0)), _d("FCF margin %", "pct", _div(fcf, rev, 100)),
            _d("Capex / sales %", "pct", _div(absv(capex), rev, 100)),
            _d("Capex / depreciation (x)", "x", _div(absv(capex), gi("Reconciled Depreciation"), 1, 2)),
            _d("Dividend payout %", "pct", _div(absv(divs), ni, 100)),
        ]) + _section("Per share", [
            _d("Diluted EPS", "raw", [None if x is None else round(x, 2) for x in eps], bold=1),
            _d("Book value per share", "raw", per_share(eq)), _d("Cash flow from operations per share", "raw", per_share(cfo)),
            _d("Free cash flow per share", "raw", per_share(fcf)), _d("Dividend per share (paid)", "raw", per_share(absv(divs))),
        ])
    )

    income_rows = _build(INCOME, gi, scale, lender) + _income_analysis(gi)
    balance_rows = _build(BALANCE, gb, scale, lender)
    bvps = _d("Book value per share", "raw", per_share(eq))
    if bvps:
        balance_rows.append(bvps)
    cash_rows = _build(CASHFLOW, gc, scale, lender) + _section("Cash flow analysis", [
        _d("FCF margin %", "pct", _div(fcf, rev, 100)), _d("CFO / EBITDA %", "pct", _div(cfo, ebitda, 100, 0)),
        _d("CFO / net profit %", "pct", _div(cfo, ni, 100, 0)),
    ])

    quarterly, ttm = None, {}
    if qinc is not None and not qinc.empty and "Total Revenue" in qinc.index:
        qcols = [c for c in sorted(qinc.columns) if _f(qinc.at["Total Revenue", c]) is not None][-8:]
        if qcols:
            gq = lambda k: _vals(qinc, k, qcols)

            def change(vals, lo, hi):
                out = []
                for i, c in enumerate(qcols):
                    base = next((j for j in range(i) if lo <= (c - qcols[j]).days <= hi), None)
                    a, b = (vals[base], vals[i]) if base is not None else (None, None)
                    out.append(round((b / a - 1) * 100, 1) if a and b is not None and a > 0 else None)
                return out
            qrows = _build([("#", "Quarterly income statement")] + QUARTERLY, gq, scale, lender)
            qrows += _income_analysis(gq, growth=False)
            qrows += _section("Sequential growth (QoQ)", [
                _d("Revenue QoQ %", "pct", change(gq("Total Revenue"), 80, 100)),
                _d("EBITDA QoQ %", "pct", change(gq("EBITDA"), 80, 100)),
                _d("Net profit QoQ %", "pct", change(gq("Net Income"), 80, 100)),
            ]) + _section("Year-on-year growth (YoY)", [
                _d("Revenue YoY %", "pct", change(gq("Total Revenue"), 355, 375)),
                _d("EBITDA YoY %", "pct", change(gq("EBITDA"), 355, 375)),
                _d("Net profit YoY %", "pct", change(gq("Net Income"), 355, 375)),
                _d("EPS YoY %", "pct", change(gq("Diluted EPS"), 355, 375)),
            ])
            quarterly = {"periods": [c.strftime("%b %Y") for c in qcols], "rows": qrows,
                         "base": [None if v is None else round(v / scale, 2) for v in gq("Total Revenue")]}
            # Trailing twelve months, only when the last four quarters are consecutive.
            last4 = qcols[-4:]
            if len(last4) == 4 and 265 <= (last4[-1] - last4[0]).days <= 285:
                def gt(k):
                    v = _vals(qinc, k, last4)
                    return [sum(v)] if all(x is not None for x in v) else [None]
                for r in _build(INCOME, gt, scale, lender) + _income_analysis(gt, growth=False):
                    # Yahoo splits costs differently in quarterly and annual data, so only
                    # lines that mean the same in both get a TTM figure.
                    if not r.get("head") and r["label"] in TTM_LINES:
                        ttm[r["label"]] = r["values"][0]

    for r in income_rows:
        if not r.get("head") and r["label"] in ttm:
            r["ttm"] = ttm[r["label"]]
    sc = lambda v: [None if x is None else round(x / scale, 2) for x in v]
    return {
        "symbol": symbol, "currency": currency, "unit_label": unit_label, "lender": lender,
        "annual": {
            "periods": [c.strftime("FY%y") if c.month == 3 else c.strftime("%b %Y") for c in cols],
            "income": income_rows, "balance": balance_rows, "cashflow": cash_rows, "ratios": ratios,
            "base": {"income": sc(rev), "cashflow": sc(rev), "balance": sc(assets)},
            "has_ttm": bool(ttm),
        },
        "quarterly": quarterly,
    }


async def financials(symbol: str) -> dict:
    return await cached(f"yf:fin3:{symbol}", 12 * 3600, _financials, symbol)
