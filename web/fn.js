'use strict';
/* India Terminal — functions. Each def(code, name, group, {sec}, run) registers a
   screen; run(w, args, sec) returns HTML or a mount function. */

/* ---------- shared data ---------- */
let _uni = null, _uniAt = 0;
async function uni() {
  if (!_uni || Date.now() - _uniAt > 45000) { _uni = await http('/api/universe'); _uniAt = Date.now(); }
  return _uni;
}
const uniReady = u => u.rows.some(r => isNum(r.last));
const UNI_WAIT = '<div class="load">The Nifty 500 price snapshot is still loading (about a minute after the server starts). This screen refreshes by itself.</div>';
const fundNote = u => (u.fund_done < u.fund_total
  ? `<div class="note">Fundamentals loaded for ${u.fund_done} of ${u.fund_total} companies — the rest are being fetched in the background (about one a second), so valuation columns fill in over ~10 minutes on first run.</div>` : '');
const short = (s, n = 18) => (s && s.length > n ? s.slice(0, n - 1) + '…' : s || '');
const fields = html => `<div class="fields">${html}</div>`;
const fld = (label, cmd, on) => `<button class="fld${on ? ' on' : ''}" data-cmd="${esc(cmd)}">${esc(label)}</button>`;
const YNOTE = '<div class="note">Fundamentals and prices: Yahoo Finance (unofficial; prices delayed). Verify against company filings before relying on a number.</div>';

/* ---------- charts ---------- */
function baseChart(box, small) {
  return LightweightCharts.createChart(box, {
    autoSize: true,
    layout: { background: { color: '#000' }, textColor: '#bdbdbd', fontFamily: 'Consolas, monospace', fontSize: 11 },
    grid: { vertLines: { color: '#141414' }, horzLines: { color: '#141414' } },
    rightPriceScale: { borderColor: '#333', scaleMargins: { top: 0.08, bottom: small ? 0.05 : 0.24 } },
    leftPriceScale: { visible: false },
    timeScale: { borderColor: '#333', timeVisible: true, secondsVisible: false },
    crosshair: { mode: 0 }, handleScroll: !small, handleScale: !small,
  });
}
const noChart = box => { box.innerHTML = '<div class="err">Chart library could not load (needs internet access to unpkg.com).</div>'; };

/* ============================================================ SECURITY MENU */
def('MENU', 'Security Menu', 'Company', { sec: true, index: true, hidden: true }, async (w, a, sec) => {
  const fns = secFns(sec);
  let head;
  if (sec.type === 'index') {
    head = `<div class="name">${esc(sec.label)} INDEX</div>`;
  } else {
    const snap = await http(`/api/snapshot?symbols=${enc(sec.symbol)}`).catch(() => null);
    const q = snap && snap[sec.symbol];
    w.setRight(q ? `Yahoo Finance · price as of ${q.date}` : '');
    head = `<div class="name">${esc((sec.name || sec.symbol).toUpperCase())}</div>
      <div class="dim">${esc(sec.industry || 'NSE-listed equity')} · NSE <span class="w">${esc(sec.symbol)}</span>${sec.idx ? ' · ' + IDXNAME[sec.idx] : ''}
        · <span class="lnk" data-act="wladd" data-s="${esc(sec.symbol)}">Add to watchlist</span></div>` +
      (q ? `<div style="margin:4px 0"><span class="px">${N(q.last)}</span> &nbsp;${P(q.chg)} <span class="dim">&nbsp;1W</span> ${P(q.r1w, 1)} <span class="dim">1M</span> ${P(q.r1m, 1)}
        <span class="dim">3M</span> ${P(q.r3m, 1)} <span class="dim">1Y</span> ${P(q.r1y, 1)} <span class="dim">&nbsp;from 52W high</span> ${P(q.from_hi, 1)}</div>` : '');
  }
  const rows = fns.map(f => `<tr data-cmd="${f.code}"><td><span data-k>${f.code}</span></td><td class="l">${esc(f.name)}</td><td class="l wrap">${esc(FDESC[f.code] || '')}</td></tr>`).join('');
  return head + `<h4>Functions available for ${esc(secLabel(sec))} <small>click one, or type its number or code and press Enter</small></h4>
    <table class="fmenu"><tbody>${rows}</tbody></table>
    <div class="note">The security stays loaded in this window: type just a function code (FA, GP 5Y, RV) to run it on ${esc(sec.type === 'index' ? sec.label : sec.symbol)}.</div>`;
});

/* ============================================================ COMPANY */
def('DES', 'Security Description', 'Company', { sec: true }, async (w, a, sec) => {
  const s = sec.symbol, e = enc(s);
  const [ov, fin, snap, fil, ev, hist] = await settle([
    http(`/api/overview/${e}`), http(`/api/financials/${e}`), http(`/api/snapshot?symbols=${e}`),
    http(`/api/filings?symbol=${e}&limit=5`), http(`/api/events?symbol=${e}`), http(`/api/history?symbol=${e}&range=1Y`),
  ]);
  const q = snap && snap[s], o = ov || {};
  if (!ov && !q) throw new Error(`No data found for ${s}.`);
  const last = q ? q.last : o.currentPrice;
  const chg = q ? q.chg : (o.currentPrice && o.previousClose ? (o.currentPrice / o.previousClose - 1) * 100 : null);
  const same = (o.currency || 'INR') === (o.financialCurrency || 'INR');
  const hi = q ? q.hi52 : o.fiftyTwoWeekHigh, lo = q ? q.lo52 : o.fiftyTwoWeekLow;
  const pos = isNum(hi) && isNum(lo) && hi > lo ? Math.max(0, Math.min(100, (last - lo) / (hi - lo) * 100)) : null;
  w.setRight(`Yahoo Finance${q ? ' · price as of ' + q.date : ''} · filings: NSE`);

  const links = `<span class="lnk" data-k data-act="wladd" data-s="${esc(s)}">Add to watchlist</span>`;
  let h = `<div class="name">${esc((o.longName || sec.name || s).toUpperCase())}</div>
    <div class="dim">${esc([o.sector, o.industry].filter(Boolean).join(' · ') || sec.industry || '')} · NSE <span class="w">${esc(s)}</span>${
    sec.idx ? ' · ' + IDXNAME[sec.idx] : ''}${isNum(o.fullTimeEmployees) ? ' · ' + N(o.fullTimeEmployees, 0) + ' employees' : ''}</div>
    <div class="links">${links}</div><div class="g2"><div>
    <div><span class="px">${N(last)}</span> &nbsp;${P(chg)} <span class="dim">INR</span></div>`;
  if (pos != null) {
    h += `<div class="rng"><i style="left:calc(${pos}% - 1px)"></i></div>
      <div style="display:flex;justify-content:space-between"><span class="w">${N(lo)}</span><span class="dim">52-week range · ${P(q ? q.from_hi : (last / hi - 1) * 100)} from high</span><span class="w">${N(hi)}</span></div>`;
  }
  h += `<div class="chart mini"></div><p class="sum">${esc(o.longBusinessSummary || '')}</p></div><div class="g2"><div><h4>Valuation</h4>${KV([
    ['Mkt cap (Cr)', CR(o.marketCap)], ['EV (Cr)', CR(o.enterpriseValue)], ['P/E trailing', X(o.trailingPE)],
    ['P/E forward', X(o.forwardPE)], ['P/B', X(o.priceToBook)], ['EV/EBITDA', same ? X(o.enterpriseToEbitda) : DASH],
    ['Div yield', isNum(o.dividendYield) ? N(o.dividendYield) + '%' : DASH], ['EPS (TTM)', N(o.trailingEps)],
    ['Book value/sh', N(o.bookValue)], ['Beta', N(o.beta)],
  ])}</div><div><h4>Quality</h4>${KV([
    ['ROE', PC(o.returnOnEquity)], ['ROA', PC(o.returnOnAssets)], ['EBITDA margin', PC(o.ebitdaMargins)],
    ['Net margin', PC(o.profitMargins)], ['Rev growth YoY', PCC(o.revenueGrowth)], ['EPS growth YoY', PCC(o.earningsGrowth)],
    ['Debt/equity', isNum(o.debtToEquity) ? X(o.debtToEquity / 100, 2) : DASH], ['Promoter+insider', PC(o.heldPercentInsiders)],
    ['Institutions', PC(o.heldPercentInstitutions)],
    ['Analyst target', isNum(o.targetMeanPrice) ? `${N(o.targetMeanPrice, 0)} <span class="dim">(${N(o.numberOfAnalystOpinions, 0)})</span>` : DASH],
  ])}</div></div></div>`;

  h += '<div class="g2"><div>';
  if (fin && fin.annual.periods.length) {
    const A = fin.annual, pick = (list, label) => list.find(r => !r.head && r.label === label);
    const rows = [pick(A.income, 'Revenue'), pick(A.income, 'EBITDA'), pick(A.income, 'Net profit'), pick(A.income, 'Diluted EPS'),
      pick(A.ratios, 'EBITDA margin %'), pick(A.ratios, 'ROE % (avg equity)'), pick(A.ratios, 'ROCE % (EBIT / equity + debt)'),
      pick(A.ratios, 'Debt / equity (x)')].filter(Boolean);
    h += `<h4>Financial summary <small>${esc(fin.unit_label)} · FA for full statements</small></h4>` + stmtTable(A.periods, rows.map(r => ({ ...r, level: 0, bold: false })), {});
  } else h += '<h4>Financial summary</h4><div class="dim">No statements available from Yahoo for this company.</div>';
  h += '</div><div>';
  if (q) {
    h += '<h4>Returns</h4>' + T(['1W', '1M', '3M', '6M', '1Y'].map(k => ({ h: k, v: r => P(r['r' + k.toLowerCase()]) })), [q]);
  }
  const evs = [...(ev || [])];
  h += '<h4>Coming up</h4>';
  if (o.nextEarnings && o.nextEarnings >= TODAY) h += `<div><span class="w">${esc(o.nextEarnings)}</span> Next results <span class="dim">(Yahoo estimate)</span></div>`;
  h += evs.slice(0, 4).map(x => `<div><span class="w">${esc(x.date)}</span> ${esc(x.kind)} · <span class="w">${esc(short(x.what, 70))}</span></div>`).join('');
  if (!evs.length && !(o.nextEarnings && o.nextEarnings >= TODAY)) h += '<div class="dim">Nothing recorded yet.</div>';
  h += '<h4>Latest filings <small>NSE</small></h4>';
  h += fil && fil.items.length
    ? fil.items.map(f => `<div>${esc(f.published.slice(5, 16))} <span class="w">${esc(short(f.summary.replace(/^.*?has informed the Exchange (about|regarding)\s*/i, '').replace(/\s*\|\s*/g, ' · '), 78))}</span> ${f.link ? `<a href="${esc(f.link)}" target="_blank" rel="noopener">open</a>` : ''}</div>`).join('')
    : '<div class="dim">None recorded since the terminal started collecting.</div>';
  h += '</div></div>';

  return win => {
    win.body.innerHTML = h;
    const box = $('.mini', win.body);
    if (!hist || !window.LightweightCharts) { box.remove(); return; }
    const chart = baseChart(box, true);
    chart.addAreaSeries({ lineColor: '#fb8b1e', topColor: 'rgba(251,139,30,.35)', bottomColor: 'rgba(251,139,30,0)', lineWidth: 1, priceLineVisible: false })
      .setData(hist.bars.map(b => ({ time: b.time, value: b.close })));
    chart.timeScale().fitContent();
    win.cleanup = () => chart.remove();
  };
});

/* Statement table. rows: {label, unit, values, level, bold, ttm} or {head, label}.
   o.view: VAL (values) | CS (common size, % of o.base) | YOY (change on previous period). */
function stmtTable(periods, rows, o) {
  o = o && typeof o === 'object' ? o : {};
  const view = o.view || 'VAL', n = periods.length;
  const showTtm = view !== 'YOY' && o.ttm && rows.some(r => isNum(r.ttm));
  const showCagr = view === 'VAL' && o.cagr && n >= 3;
  const neg = (v, text) => (v < 0 ? `<span class="dn">${text}</span>` : text);
  const value = (v, r) => {
    if (!isNum(v)) return DASH;
    if (r.unit === 'pct') return /growth|QoQ|YoY/i.test(r.label) ? P(v, 1) : neg(v, N(v, 1) + '%');
    if (r.unit === 'cr') return neg(v, N(v, Math.abs(v) < 100 ? 1 : 0));
    return neg(v, N(v, r.unit === 'days' ? 0 : 2));
  };
  const cell = (r, i) => {
    const v = r.values[i];
    if (view === 'CS') {
      if (r.unit !== 'cr') return `<span class="dim">${value(v, r)}</span>`;
      return isNum(v) && o.base && o.base[i] ? neg(v, N(v / o.base[i] * 100, 1) + '%') : DASH;
    }
    if (view === 'YOY') {
      const p = i > 0 ? r.values[i - 1] : null;
      if (!isNum(v) || !isNum(p)) return DASH;
      if (r.unit === 'pct') return `<span class="${cls(v - p)}">${v - p > 0 ? '+' : ''}${N(v - p, 1)} pp</span>`;
      return p > 0 ? P((v / p - 1) * 100, 1) : DASH;
    }
    return value(v, r);
  };
  const cagr = r => {
    if (!['cr', 'raw'].includes(r.unit)) return DASH;
    const idx = r.values.map((v, i) => (isNum(v) ? i : -1)).filter(i => i >= 0);
    if (idx.length < 2) return DASH;
    const a = r.values[idx[0]], b = r.values[idx[idx.length - 1]], yrs = idx[idx.length - 1] - idx[0];
    return a > 0 && b > 0 && yrs >= 2 ? P((Math.pow(b / a, 1 / yrs) - 1) * 100, 1) : DASH;
  };
  const cols = n + 1 + (showTtm ? 1 : 0) + (showCagr ? 1 : 0);
  const head = `<th class="l">${esc(o.corner || '')}</th>` + periods.map(p => `<th>${esc(p)}</th>`).join('') +
    (showTtm ? '<th class="y">TTM</th>' : '') + (showCagr ? `<th>CAGR ${n - 1}Y</th>` : '');
  const body = rows.map(r => {
    if (r.head) return `<tr class="sec"><td colspan="${cols}">${esc(r.label)}</td></tr>`;
    const rc = (r.bold ? 'tot' : '') + (r.unit === 'pct' || r.unit === 'x' || r.unit === 'days' ? ' sub' : '');
    return `<tr class="${rc}"><td style="padding-left:${7 + (r.level || 0) * 14}px">${esc(r.label)}</td>` +
      r.values.map((_, i) => `<td>${cell(r, i)}</td>`).join('') +
      (showTtm ? `<td class="y">${view === 'CS' ? DASH : value(r.ttm, r)}</td>` : '') +
      (showCagr ? `<td>${cagr(r)}</td>` : '') + '</tr>';
  }).join('');
  return `<table class="stmt"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

def('FA', 'Financial Analysis', 'Company', { sec: true }, async (w, a, sec) => {
  const st = w.st.FA = w.st.FA || { tab: 'IS', view: 'VAL' };
  a.map(x => x.toUpperCase()).forEach(x => {
    if (['IS', 'BS', 'CF', 'RAT', 'Q'].includes(x)) st.tab = x;
    else if (['VAL', 'CS', 'YOY'].includes(x)) st.view = x;
  });
  w.cur.args = [st.tab, st.view];
  const d = await http(`/api/financials/${enc(sec.symbol)}`);
  const tab = st.tab;
  w.setTabs([['IS', 'Income statement'], ['BS', 'Balance sheet'], ['CF', 'Cash flow'], ['RAT', 'Ratios'], ['Q', 'Quarterly']]
    .map(([c, l]) => ({ label: l, cmd: `FA ${c}`, on: c === tab })));
  w.setRight(`${d.unit_label} · consolidated where available · Yahoo Finance`);
  const A = d.annual, key = { IS: 'income', BS: 'balance', CF: 'cashflow', RAT: 'ratios' }[tab];
  const views = tab === 'RAT' ? [['VAL', 'Values'], ['YOY', 'Change']]
    : tab === 'Q' ? [['VAL', 'Values'], ['CS', '% of revenue'], ['YOY', 'QoQ change']]
      : [['VAL', 'Values'], ['CS', tab === 'BS' ? '% of total assets' : '% of revenue'], ['YOY', 'YoY change']];
  const view = views.some(v => v[0] === st.view) ? st.view : 'VAL';
  const span = tab === 'Q' ? `last ${d.quarterly ? d.quarterly.periods.length : 0} quarters` : `${A.periods.length} years`;
  const bar = fields(`<label>View</label>${views.map(([c, l]) => fld(l, `FA ${c}`, c === view)).join('')}<span class="sp"></span><span class="dim">${
    esc(sec.symbol)} · ${span}${tab === 'IS' && A.has_ttm ? ' + TTM' : ''}</span>`);
  let table, note;
  if (tab === 'Q') {
    if (!d.quarterly) return '<div class="dim">No quarterly statements available from Yahoo for this company.</div>';
    table = stmtTable(d.quarterly.periods, d.quarterly.rows, { view, base: d.quarterly.base, corner: d.unit_label });
    note = 'Yahoo groups costs differently in quarterly data, so quarterly gross profit and operating expenses are not comparable with the annual statement; revenue, EBITDA, PBT and net profit are. Yahoo also sometimes omits a quarter; QoQ and YoY rows are filled only where the comparison quarter is present. For the full set, open the results filing under CN.';
  } else {
    const rows = A[key];
    if (!rows.length) return '<div class="dim">Not available for this company.</div>';
    table = stmtTable(A.periods, rows, { view, base: A.base[key], ttm: tab === 'IS', cagr: tab !== 'RAT', corner: tab === 'RAT' ? '' : d.unit_label });
    note = tab === 'RAT' ? 'Working-capital days and ROCE use year-end balances; ROE and ROA use average balances. Ratios that do not apply to a company (for example inventory days for a bank) are omitted.'
      : tab === 'IS' ? 'TTM is the sum of the last four quarters, shown only when Yahoo has all four. CAGR is from the first to the last year shown.'
        : 'Indented lines are components of the bold total below them. Lines Yahoo does not report for this company are omitted.';
  }
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = bar + table + `<div style="padding:0 8px 6px"><div class="note">${note}</div>${YNOTE}</div>`;
  };
});

def('RV', 'Relative Valuation', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/peers/${enc(sec.symbol)}`);
  const me = d.rows.find(r => r.symbol === d.symbol), peers = d.rows.filter(r => r.symbol !== d.symbol);
  w.setRight(`Peers: ${d.basis} · Nifty 500 · Yahoo Finance`);
  if (!peers.length) return `<div class="dim">No peer set for ${esc(sec.symbol)} (${esc(d.basis)}).</div>`;
  const keys = ['mcap', 'pe', 'fpe', 'pb', 'ev_ebitda', 'roe', 'opm', 'rev_g', 'eps_g', 'dy', 'r1m', 'r1y'];
  const med = k => { const v = peers.map(r => r[k]).filter(isNum).sort((x, y) => x - y); return v.length ? (v[(v.length - 1) >> 1] + v[v.length >> 1]) / 2 : null; };
  const median = { symbol: 'Peer median', _sum: 1 }, prem = { symbol: 'Premium to median', _sum: 1, _prem: 1 };
  keys.forEach(k => {
    median[k] = med(k);
    prem[k] = ['pe', 'fpe', 'pb', 'ev_ebitda'].includes(k) && isNum(me[k]) && median[k] > 0 ? (me[k] / median[k] - 1) * 100 : null;
  });
  const mult = k => r => (r._prem ? P(r[k], 0) : X(r[k]));
  const frac = (k, col) => r => (r._prem ? DASH : col ? PCC(r[k]) : PC(r[k]));
  const cols = [
    { h: 'Company', k: 'symbol', v: r => (r._sum ? esc(r.symbol) : `${esc(r.symbol)} <span class="dim">${esc(short(r.name, 22))}</span>`) },
    { h: 'MCap Cr', k: 'mcap', v: r => (r._prem ? DASH : CR(r.mcap)) }, { h: 'P/E', k: 'pe', v: mult('pe') },
    { h: 'Fwd P/E', k: 'fpe', v: mult('fpe') }, { h: 'P/B', k: 'pb', v: mult('pb') }, { h: 'EV/EBITDA', k: 'ev_ebitda', v: mult('ev_ebitda') },
    { h: 'ROE', k: 'roe', v: frac('roe') }, { h: 'OPM', k: 'opm', v: frac('opm') }, { h: 'Rev g', k: 'rev_g', v: frac('rev_g', 1) },
    { h: 'EPS g', k: 'eps_g', v: frac('eps_g', 1) }, { h: 'Yld', k: 'dy', v: r => (r._prem || !isNum(r.dy) ? DASH : N(r.dy, 1) + '%') },
    { h: '1M', k: 'r1m', v: r => (r._prem ? DASH : P(r.r1m, 1)) }, { h: '1Y', k: 'r1y', v: r => (r._prem ? DASH : P(r.r1y, 1)) },
  ];
  return T(cols, [me, ...sortRows(peers, w.sort, 'mcap'), median, prem], {
    sort: w.sort, sym: r => (r._sum || r.symbol === d.symbol ? null : r.symbol), cls: r => (r._sum ? 'sum' : r.symbol === d.symbol ? 'hl' : ''),
  }) + '<div class="note">Peers are Nifty 500 companies in the same Yahoo industry (falling back to the NSE sector). Multiples are trailing unless marked forward; growth is the latest quarter year-on-year.</div>' + YNOTE;
});

const markTerms = (html, terms) => {
  const ws = (terms || []).filter(t => t && t.length > 1 && !/\s/.test(t)).map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  return ws.length ? html.replace(new RegExp(`(?<![\\w&])(${ws.join('|')})`, 'gi'), '<mark>$1</mark>') : html;
};
const filingRows = (d, withCo, terms) => T([
  ...(withCo ? [{ h: 'Company', v: r => (r.symbol ? esc(r.symbol) : `<span class="dim">${esc(short(r.company, 24))}</span>`) }] : []),
  { h: 'Filed', l: true, v: r => `<span class="${withCo ? 'w' : 'dim'}">${esc(r.published.slice(r.published.slice(0, 4) === TODAY.slice(0, 4) ? 5 : 0, 16))}</span>` },
  { h: 'Type', l: true, v: r => `<span class="y">${esc(d.feeds[r.feed] || r.feed)}</span>` },
  { h: 'Detail', l: true, cls: 'wrap', v: r => `${markTerms(esc(r.summary.replace(/^.*?has informed the Exchange (about|regarding)\s*/i, '').replace(/\s*\|\s*/g, ' · ')), terms)} ${
    r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">open</a>` : ''}${/\.pdf$/i.test(r.link || '') ? ` · <span class="lnk" data-cmd="AI SRC ${esc(r.link)}">ask AI</span>` : ''}` },
], d.items, { sym: r => (withCo ? r.symbol : null) });

const newsRows = (items, n) => `<table class="news"><tbody>${items.slice(0, n).map(i =>
  `<tr><td>${esc(ago(i.ts))}</td><td class="l"><span class="y">${esc(short(i.source, 20))}</span></td><td class="l wrap"><a href="${esc(i.link)}" target="_blank" rel="noopener">${esc(i.title)}</a></td></tr>`).join('')}</tbody></table>`;

def('CN', 'Company News & Filings', 'Company', { sec: true }, async (w, a, sec) => {
  const A = a.map(x => x.toUpperCase());
  const tab = ['FIL', 'NEWS'].includes(A[0]) ? A[0] : 'ALL';
  const st = w.st.CN = w.st.CN && w.st.CN.sym === sec.symbol ? w.st.CN : { sym: sec.symbol, pages: 1 };
  if (A.includes('MORE')) st.pages++; else if (tab !== 'FIL' || A.length === 1) st.pages = 1;
  w.cur.args = [tab];
  const limit = tab === 'FIL' ? 300 * st.pages : 60;
  const [fil, news] = await settle([http(`/api/filings?symbol=${enc(sec.symbol)}&limit=${limit}`), tab === 'FIL' ? null : http(`/api/news/${enc(sec.symbol)}`)]);
  w.setTabs([['ALL', 'All'], ['FIL', 'Exchange filings'], ['NEWS', 'News']].map(([c, l]) => ({ label: l, cmd: `CN ${c}`, on: c === tab })));
  w.setRight('Filings: NSE · News: Google News');
  if (st.pages === 1) w.refreshEvery(120);
  let h = '';
  if (tab !== 'NEWS') {
    const n = fil ? fil.items.length : 0, total = fil ? fil.symbol_total || n : 0;
    h += `<h4>Exchange filings <small>NSE · ${N(n, 0)} of ${N(total, 0)} stored${n ? ', back to ' + esc(fil.items[n - 1].published.slice(0, 10)) : ''}</small></h4>`;
    if (tab === 'FIL') h += fields(`<label>Search ${esc(sec.symbol)}’s filings</label><input class="in wide" data-run="FS sym:${esc(sec.symbol)}" placeholder="e.g. dividend, “credit rating”, from:2024-01-01" autocomplete="off"><span class="sp"></span><span class="dim">Enter to search</span>`);
    h += n ? filingRows(fil, false) : '<div class="dim">No filings stored for this company yet.</div>';
    if (tab === 'FIL' && n < total) h += `<div class="more"><span class="lnk" data-cmd="CN FIL MORE">Show 300 more (${N(total - n, 0)} older filings)</span></div>`;
    else if (tab === 'ALL' && total > n) h += `<div class="more"><span class="lnk" data-cmd="CN FIL">All ${N(total, 0)} filings, with search</span></div>`;
  }
  if (tab !== 'FIL') {
    h += '<h4>News <small>last 30 days</small></h4>' + (news && news.length ? newsRows(news, tab === 'NEWS' ? 60 : 25) : '<div class="dim">No recent headlines found.</div>');
  }
  return h;
});

/* Search every stored filing since 2020. */
def('FS', 'Filing Search', 'Market', {}, async (w, a) => {
  const st = w.st.FS = w.st.FS || { q: '', pages: 1 };
  const text = a.join(' ').trim();
  if (/^more$/i.test(text)) st.pages++;
  else if (text) { st.q = text; st.pages = 1; }
  w.cur.args = st.q ? st.q.split(' ') : [];
  const box = fields(`<label>Search filings</label><input class="in wide" data-run="FS" value="${esc(st.q)}" placeholder="buyback · “preferential issue” · sym:SBIN dividend · from:2024-01-01 to:2024-06-30" autocomplete="off"><span class="sp"></span><span class="dim">Enter to search</span>`);
  const examples = '<div class="note" style="padding:4px 8px">Words match the start of words in the company name, symbol and filing text; every word must match. Put a phrase in “quotes”. Narrow with <span class="y">sym:SBIN</span>, <span class="y">from:2024-01-01</span>, <span class="y">to:2024-12-31</span>. Examples: <span class="lnk" data-cmd="FS buyback">FS buyback</span> · <span class="lnk" data-cmd=\'FS "credit rating" downgrade\'>FS “credit rating” downgrade</span> · <span class="lnk" data-cmd="FS resignation auditor">FS resignation auditor</span> · <span class="lnk" data-cmd="FS sym:RELIANCE from:2025-01-01 acquisition">FS sym:RELIANCE acquisition</span></div>';
  if (!st.q) return win => { win.body.className = 'body flush'; win.body.innerHTML = box + examples; };
  const d = await http(`/api/filings/search?q=${enc(st.q)}&limit=${200 * st.pages}`);
  w.setRight(`NSE announcements stored back to ${d.oldest ? d.oldest.slice(0, 10) : '—'} · full-text index`);
  if (d.error) return win => { win.body.className = 'body flush'; win.body.innerHTML = box + `<div class="err" style="padding:4px 8px">${esc(d.error)}</div>` + examples; };
  const n = d.items.length;
  const head = `<div class="dim" style="padding:3px 8px">${d.capped ? 'More than 20,000' : N(d.total, 0)} filings match${n ? `, newest first · showing ${N(n, 0)}` : ''}</div>`;
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = box + head + (n ? filingRows(d, true, d.query.terms) : '<div class="dim" style="padding:4px 8px">Nothing matches. Try fewer words or drop a filter.</div>') +
      (n < d.total ? `<div class="more"><span class="lnk" data-cmd="FS MORE">Show 200 more</span></div>` : '') + (n ? '' : examples);
  };
});

def('CACS', 'Corporate Actions', 'Company', { sec: true }, async (w, a, sec) => {
  const from = new Date(); from.setFullYear(from.getFullYear() - 5);
  const d = await nse('get_corporate_actions', { symbol: sec.symbol, fromDate: from.toLocaleDateString('en-CA'), toDate: TODAY });
  w.setRight('NSE · last 5 years');
  const rows = [...(d.actions || [])].reverse();
  if (!rows.length) return '<div class="dim">No corporate actions in the last five years.</div>';
  return T([{ h: 'Ex-date', v: r => esc(r.exDate) }, { h: 'Type', l: true, v: r => `<span class="y">${esc(r.actionType)}</span>` },
    { h: 'Purpose', l: true, v: r => esc(r.purpose) },
    { h: 'Adj factor', v: r => (r.adjustmentFactor === 1 ? DASH : N(r.adjustmentFactor, 4)) }], rows);
});

def('COMP', 'Comparative Returns', 'Company', { sec: true }, async (w, a, sec) => {
  const index = a.length ? a.join(' ') : 'Nifty 50';
  const periods = [[1, '1M'], [3, '3M'], [6, '6M'], [12, '1Y'], [24, '2Y']];
  const res = await settle(periods.map(([m]) => nse('get_stock_vs_index', { symbol: sec.symbol, indexName: index, months: m, date: TODAY })));
  w.setTabs(['Nifty 50', 'Nifty 500', 'Nifty Bank', 'Nifty IT', 'Nifty Midcap 100'].map(n => ({ label: 'vs ' + n, cmd: `COMP ${n}`, on: n.toLowerCase() === index.toLowerCase() })));
  w.setRight('NSE · price returns, split/bonus adjusted');
  const rows = periods.map(([, label], i) => ({ label, d: res[i] })).filter(r => r.d);
  if (!rows.length) throw new Error(`No comparison available for ${sec.symbol} against ${index}.`);
  return T([{ h: 'Period', v: r => esc(r.label) }, { h: 'From', v: r => esc(r.d.base_date) },
    { h: esc(sec.symbol), v: r => P(r.d.stock.return_pct) }, { h: esc(index), v: r => P(r.d.index.return_pct) },
    { h: 'Relative (pts)', v: r => P(r.d.outperformance_pct_points).replace('%', '') }, { h: 'Beta', v: r => N(r.d.beta) },
    { h: 'Correlation', v: r => N(r.d.correlation) }], rows) +
    '<div class="note">Beta and correlation are from daily changes within each window; NSE’s history here starts in 2024, so longer windows may be missing.</div>';
});

def('NOTE', 'Research Notes', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/notes/${enc(sec.symbol)}`);
  return win => {
    win.body.innerHTML = `<div class="dim" style="margin-bottom:4px">Your notes on ${esc(sec.symbol)} — saved on this computer as you type. <span class="state"></span></div>`;
    const ta = document.createElement('textarea');
    ta.value = d.body;
    ta.placeholder = 'Thesis · what the market is missing · key triggers · valuation · risks · questions for management';
    win.body.appendChild(ta);
    const state = $('.state', win.body);
    let timer;
    const save = async () => {
      try { await http(`/api/notes/${enc(sec.symbol)}`, jsonOpts('PUT', { body: ta.value })); state.textContent = 'Saved.'; }
      catch (e) { state.textContent = 'Save failed: ' + e.message; }
    };
    ta.addEventListener('input', () => { state.textContent = 'Editing…'; clearTimeout(timer); timer = setTimeout(save, 600); });
    win.cleanup = () => clearTimeout(timer);
  };
});

/* ============================================================ CHARTS */
const RANGES = ['1D', '5D', '1M', '3M', '6M', 'YTD', '1Y', '3Y', '5Y', '10Y', 'MAX'];

async function loadBars(sec, range) {
  if (sec.type === 'index' && !sec.y) {
    const months = { '1M': 1, '3M': 3, '6M': 6 }[range] || 12;
    const d = await http(`/api/index_history?name=${enc(sec.name)}&months=${months}`);
    return { bars: d.bars, sma50: [], sma200: [], events: [], intraday: false, src: 'NSE (about one year of history)' };
  }
  const d = await http(`/api/history?symbol=${enc(sec.type === 'index' ? sec.y : sec.symbol)}&range=${range}`);
  return { ...d, src: 'Yahoo Finance · adjusted for splits and bonuses' + (d.intraday ? ' · delayed' : '') };
}

def('GP', 'Price Chart', 'Company', { sec: true, index: true }, async (w, a, sec) => {
  const st = w.st.GP = w.st.GP || { range: '1Y', mode: 'C', vs: false };
  a.map(x => x.toUpperCase()).forEach(x => {
    if (RANGES.includes(x)) st.range = x;
    else if (x === 'LINE') st.mode = 'L'; else if (x === 'CANDLE') st.mode = 'C'; else if (x === 'VS') st.vs = !st.vs;
  });
  w.cur.args = [st.range];
  const isNifty = sec.type === 'index' && sec.y === '^NSEI';
  const [d, cmp] = await Promise.all([
    loadBars(sec, st.range),
    st.vs && !isNifty ? http(`/api/history?symbol=${enc('^NSEI')}&range=${st.range}`).catch(() => null) : null,
  ]);
  const bars = d.bars, first = bars[0], last = bars[bars.length - 1];
  const ret = (last.close / first.close - 1) * 100;
  const hi = Math.max(...bars.map(b => b.high)), lo = Math.min(...bars.map(b => b.low));
  w.setRight(d.src);
  const head = fields(RANGES.map(r => fld(r, `GP ${r}`, r === st.range)).join('') +
    `<label>Type</label>${fld('Candle', 'GP CANDLE', st.mode === 'C')}${fld('Line', 'GP LINE', st.mode === 'L')}` +
    (isNifty ? '' : `<label>Compare</label>${fld('vs NIFTY', 'GP VS', st.vs)}`) +
    `<span class="sp"></span><span class="w">${P(ret)}</span><span class="dim">&nbsp;Hi ${N(hi)} · Lo ${N(lo)}</span>`);
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = head + '<div class="chart"><div class="legend"></div></div>';
    const box = $('.chart', win.body), legend = $('.legend', win.body);
    if (!window.LightweightCharts) return noChart(box);
    const chart = baseChart(box, false);
    let main;
    if (st.mode === 'C') {
      main = chart.addCandlestickSeries({ upColor: '#4af6c3', downColor: '#ff433d', borderVisible: false, wickUpColor: '#4af6c3', wickDownColor: '#ff433d' });
      main.setData(bars);
    } else {
      main = chart.addAreaSeries({ lineColor: '#f1f1f1', topColor: 'rgba(74,168,255,.25)', bottomColor: 'rgba(74,168,255,0)', lineWidth: 1 });
      main.setData(bars.map(b => ({ time: b.time, value: b.close })));
    }
    const thin = { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
    if (d.sma50.length) chart.addLineSeries({ ...thin, color: '#fb8b1e' }).setData(d.sma50);
    if (d.sma200.length) chart.addLineSeries({ ...thin, color: '#4aa8ff' }).setData(d.sma200);
    if (cmp && cmp.bars.length) {
      const base = cmp.bars[0].close, byTime = new Map(cmp.bars.map(b => [b.time, b.close]));
      chart.addLineSeries({ ...thin, color: '#ffd23f', lineStyle: 2 }).setData(
        bars.filter(b => byTime.has(b.time)).map(b => ({ time: b.time, value: +(byTime.get(b.time) / base * first.close).toFixed(2) })));
    }
    if (bars.some(b => b.volume)) {
      const v = chart.addHistogramSeries({ priceFormat: { type: 'volume' }, priceScaleId: 'vol' });
      chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      v.setData(bars.map(b => ({ time: b.time, value: b.volume, color: b.close >= b.open ? 'rgba(74,246,195,.4)' : 'rgba(255,67,61,.4)' })));
    }
    if (d.events.length && st.mode === 'C') {
      main.setMarkers(d.events.map(e => ({ time: e.time, position: 'aboveBar', color: '#4aa8ff', shape: 'arrowDown', text: e.type === 'D' ? 'D' : 'S' })));
    }
    const idx = new Map(bars.map((b, i) => [b.time, i]));
    const show = b => {
      const i = idx.get(b.time), prev = i > 0 ? bars[i - 1].close : b.open;
      const when = typeof b.time === 'number' ? new Date(b.time * 1000).toISOString().slice(5, 16).replace('T', ' ') : b.time;
      legend.innerHTML = `${esc(secLabel(sec))} <b>${esc(when)}</b> <b>O</b> ${N(b.open)} <b>H</b> ${N(b.high)} <b>L</b> ${N(b.low)} <b>C</b> ${N(b.close)} ${P((b.close / prev - 1) * 100)}${
        b.volume ? ` <b>V</b> ${VOL(b.volume)}` : ''}${d.sma50.length ? ' <b style="color:#fb8b1e">━ 50D</b> <b style="color:#4aa8ff">━ 200D</b>' : ''}${cmp ? ' <b style="color:#ffd23f">┄ NIFTY rebased</b>' : ''}`;
    };
    show(last);
    chart.subscribeCrosshairMove(p => {
      let t = p.time;
      if (t && typeof t === 'object') t = `${t.year}-${String(t.month).padStart(2, '0')}-${String(t.day).padStart(2, '0')}`;
      show(t != null && idx.has(t) ? bars[idx.get(t)] : last);
    });
    chart.timeScale().fitContent();
    win.cleanup = () => chart.remove();
    if (d.intraday) win.refreshEvery(60);
  };
});

def('HP', 'Historical Prices', 'Company', { sec: true, index: true }, async (w, a, sec) => {
  const opts = ['1M', '3M', '6M', '1Y', '3Y'];
  const range = opts.includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : '3M';
  const d = await loadBars(sec, range);
  w.setRight(d.src);
  const rows = d.bars.map((b, i) => ({ ...b, chg: i ? (b.close / d.bars[i - 1].close - 1) * 100 : null })).reverse();
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = fields(opts.map(r => fld(r, `HP ${r}`, r === range)).join('')) + T([
      { h: 'Date', v: r => esc(r.time) }, { h: 'Open', v: r => N(r.open) }, { h: 'High', v: r => N(r.high) },
      { h: 'Low', v: r => N(r.low) }, { h: 'Close', v: r => N(r.close) }, { h: 'Chg %', v: r => P(r.chg) },
      { h: 'Volume', v: r => VOL(r.volume) }], rows);
  };
});

/* ============================================================ MARKET */
const KEY_INDICES = ['nifty 50', 'nifty next 50', 'nifty 100', 'nifty 500', 'nifty midcap 100', 'nifty midcap 150', 'nifty smallcap 100',
  'nifty smallcap 250', 'nifty microcap 250', 'india vix', 'nifty bank', 'nifty private bank', 'nifty psu bank', 'nifty financial services',
  'nifty it', 'nifty auto', 'nifty pharma', 'nifty healthcare index', 'nifty fmcg', 'nifty metal', 'nifty realty', 'nifty energy',
  'nifty oil & gas', 'nifty infrastructure', 'nifty media', 'nifty consumer durables', 'nifty commodities', 'nifty india defence',
  'nifty pse', 'nifty cpse', 'nifty mnc', 'nifty capital markets', 'nifty india consumption'];

def('WEI', 'Index Monitor', 'Market', {}, async (w, a) => {
  const per = ['1D', '1W', '1M', '3M', '6M', '1Y'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'MON';
  w.setTabs([{ label: 'Monitor', cmd: 'WEI', on: per === 'MON' }, ...['1D', '1W', '1M', '3M', '6M', '1Y'].map(p => ({ label: `Leaders ${p}`, cmd: `WEI ${p}`, on: p === per }))]);
  const icmd = name => `${name} INDEX GP`;
  if (per !== 'MON') {
    const d = await nse('get_index_movers', { date: 'today', period: per, n: 25, scope: 'equity' });
    w.setRight(`NSE · as of ${d.date}`);
    const cols = [{ h: 'Index', v: r => esc(r.index) }, { h: 'Close', v: r => N(r.close) }, { h: per, v: r => P(r.return_pct), cls: 'heat', style: r => heat(r.return_pct, per === '1D' ? 3 : 15) }];
    return `<div class="g2"><div><h4>Strongest</h4>${T(cols, d.gainers || [], { cmd: r => icmd(r.index) })}</div><div><h4>Weakest</h4>${T(cols, d.losers || [], { cmd: r => icmd(r.index) })}</div></div>`;
  }
  const [snap, cues, breadth, live] = await settle([nse('get_index_snapshot', { date: 'today', filter: '' }), http('/api/cues'), nse('get_market_breadth', { date: TODAY }), http('/api/indices/live')]);
  if (!snap) throw new Error('NSE index data is unavailable right now.');
  const L = (live && live.indices) || {};
  const nLive = Object.keys(L).length;
  const asOf = nLive ? new Date(Math.max(...Object.values(L).map(x => x.as_of)) * 1000).toLocaleTimeString('en-IN', { hour12: false, hour: '2-digit', minute: '2-digit' }) : null;
  w.setRight(nLive ? `levels live from Yahoo, as of ${asOf} (about 1–15 min delayed) · P/E, P/B, yield: NSE end-of-day ${snap.date}`
    : `NSE end-of-day ${snap.date} · global: Yahoo (delayed)`);
  w.refreshEvery(nLive && live.market_open ? 60 : 120);
  const rows = snap.indices.filter(r => KEY_INDICES.includes(r.indexName.toLowerCase())).map(r => {
    const x = L[r.indexName.toLowerCase()];
    return x ? { ...r, close: x.last, pctChange: isNum(x.chg) ? x.chg : r.pctChange, live: true } : r;
  });
  let right = '<h4>Global cues</h4>' + (cues ? T([{ h: '', v: r => esc(r.label) }, { h: 'Last', v: r => N(r.last) }, { h: 'Chg', v: r => P(r.chg) }, { h: 'As of', v: r => `<span class="dim">${esc(r.date.slice(5))}</span>` }], cues.cues) : '<div class="dim">Unavailable.</div>');
  if (breadth) {
    right += '<h4>NSE breadth</h4>' + KV([['Advances', `<span class="up">${N(breadth.advances, 0)}</span>`], ['Declines', `<span class="dn">${N(breadth.declines, 0)}</span>`],
      ['Unchanged', N(breadth.unchanged, 0)], ['Adv/Dec ratio', N(breadth.ad_ratio)]]);
  }
  return `<div class="g2"><div><h4>Indian indices <small>click for chart</small></h4>${T([
    { h: 'Index', v: r => esc(r.indexName) + (r.live ? '' : ' <span class="dim" title="no live price; end-of-day close">eod</span>') }, { h: nLive ? 'Last' : 'Close', v: r => N(r.close) }, { h: 'Chg %', v: r => P(r.pctChange), cls: 'heat', style: r => heat(r.pctChange, 3) },
    { h: 'P/E', v: r => N(r.pe, 1) }, { h: 'P/B', v: r => N(r.pb, 1) }, { h: 'Yld', v: r => N(r.divYield, 1) }], rows, { cmd: r => icmd(r.indexName) })}</div><div>${right}</div></div>`;
});

const UCOLS = {
  symbol: { h: 'Symbol', k: 'symbol', v: r => esc(r.symbol) },
  industry: { h: 'Industry', k: 'industry', l: true, v: r => `<span class="dim">${esc(short(r.industry, 20))}</span>` },
  mcap: { h: 'MCap Cr', k: 'mcap', v: r => CR(r.mcap) }, last: { h: 'Last', k: 'last', v: r => N(r.last) },
  chg: { h: '1D', k: 'chg', v: r => P(r.chg), cls: 'heat', style: r => heat(r.chg, 5) },
  r1w: { h: '1W', k: 'r1w', v: r => P(r.r1w, 1) }, r1m: { h: '1M', k: 'r1m', v: r => P(r.r1m, 1) },
  r3m: { h: '3M', k: 'r3m', v: r => P(r.r3m, 1) }, r6m: { h: '6M', k: 'r6m', v: r => P(r.r6m, 1) }, r1y: { h: '1Y', k: 'r1y', v: r => P(r.r1y, 1) },
  from_hi: { h: 'Fr 52wH', k: 'from_hi', v: r => P(r.from_hi, 1) }, vol_ratio: { h: 'Vol x', k: 'vol_ratio', v: r => X(r.vol_ratio) },
  turnover: { h: 'T/O Cr', k: 'turnover', v: r => N(r.turnover, 0) }, pe: { h: 'P/E', k: 'pe', v: r => X(r.pe) }, pb: { h: 'P/B', k: 'pb', v: r => X(r.pb) },
  roe: { h: 'ROE', k: 'roe', v: r => PC(r.roe, 0) }, rev_g: { h: 'Rev g', k: 'rev_g', v: r => PCC(r.rev_g, 0) }, eps_g: { h: 'EPS g', k: 'eps_g', v: r => PCC(r.eps_g, 0) },
  trend: { h: 'Trend', v: r => (r.above200 == null ? DASH : `<span class="${r.above50 ? 'up' : 'dn'}">50</span> <span class="${r.above200 ? 'up' : 'dn'}">200</span>`) },
};
const ucols = keys => keys.map(k => UCOLS[k]);

def('MOST', 'Most Active & Movers', 'Market', {}, async (w, a) => {
  const TABS = { GAIN: ['Gainers', 'chg', -1], LOSE: ['Losers', 'chg', 1], TO: ['Turnover', 'turnover', -1], VOL: ['Volume surge', 'vol_ratio', -1], HIGH: ['Near 52W high', 'from_hi', -1], LOW: ['Furthest from high', 'from_hi', 1] };
  const tab = TABS[(a[0] || '').toUpperCase()] ? a[0].toUpperCase() : 'GAIN';
  const u = await uni();
  w.setTabs(Object.entries(TABS).map(([c, t]) => ({ label: t[0], cmd: `MOST ${c}`, on: c === tab })));
  w.refreshEvery(60);
  if (!uniReady(u)) return UNI_WAIT;
  const live = u.rows.filter(r => isNum(r.last));
  w.setRight(`Nifty 500 · Yahoo, as of ${live[0].date}`);
  const rows = sortRows(live, w.sort || { key: TABS[tab][1], dir: TABS[tab][2] }).slice(0, 40);
  return T(ucols(['symbol', 'industry', 'last', 'chg', 'r1w', 'r1m', 'from_hi', 'vol_ratio', 'turnover']), rows, { sort: w.sort, sym: r => r.symbol });
});

def('IMAP', 'Sector Map', 'Market', {}, async (w) => {
  const u = await uni();
  w.refreshEvery(60);
  if (!uniReady(u)) return UNI_WAIT;
  const live = u.rows.filter(r => isNum(r.last));
  w.setRight(`Nifty 500 by NSE industry · median member return · as of ${live[0].date}`);
  const med = (list, k) => { const v = list.map(r => r[k]).filter(isNum).sort((x, y) => x - y); return v.length ? v[v.length >> 1] : null; };
  const groups = {};
  live.forEach(r => (groups[r.industry] = groups[r.industry] || []).push(r));
  const rows = Object.entries(groups).map(([industry, list]) => {
    const best = [...list].sort((x, y) => y.chg - x.chg);
    return { industry, n: list.length, adv: list.filter(r => r.chg > 0).length, chg: med(list, 'chg'), r1w: med(list, 'r1w'), r1m: med(list, 'r1m'),
      r3m: med(list, 'r3m'), r1y: med(list, 'r1y'), best: best[0], worst: best[best.length - 1] };
  });
  const hc = (k, full, h) => ({ h, k, v: r => P(r[k], 1), cls: 'heat', style: r => heat(r[k], full) });
  return T([{ h: 'Industry', k: 'industry', v: r => esc(r.industry) }, { h: '#', k: 'n', v: r => r.n },
    { h: 'Adv/Dec', k: 'adv', v: r => `<span class="up">${r.adv}</span>/<span class="dn">${r.n - r.adv}</span>` },
    hc('chg', 2.5, '1D'), hc('r1w', 6, '1W'), hc('r1m', 12, '1M'), hc('r3m', 20, '3M'), hc('r1y', 40, '1Y'),
    { h: 'Best today', l: true, v: r => `${esc(r.best.symbol)} ${P(r.best.chg, 1)}` }, { h: 'Worst today', l: true, v: r => `${esc(r.worst.symbol)} ${P(r.worst.chg, 1)}` }],
  sortRows(rows, w.sort, 'chg'), { sort: w.sort, cmd: r => `EQS IND ${r.industry}` }) + '<div class="note">Click an industry to list its members in the screener.</div>';
});

const PRESETS = {
  ALL: ['All', () => true, 'mcap', -1],
  HIGH: ['Near 52W high', r => r.from_hi >= -3, 'from_hi', -1],
  MOM: ['Momentum leaders', r => r.above50 && r.above200 && r.r3m > 0 && r.r6m > 0, 'r6m', -1],
  DOWN: ['Beaten down', r => r.from_hi <= -30, 'from_hi', 1],
  VOL: ['Volume surge', r => r.vol_ratio >= 2, 'vol_ratio', -1],
  QV: ['Quality at a price', r => r.roe >= 0.18 && r.pe > 0 && r.pe <= 25 && (r.de == null || r.de < 100), 'roe', -1],
  GROW: ['Growth', r => r.rev_g >= 0.15 && r.eps_g >= 0.15, 'eps_g', -1],
};
/* Your own screening rule. Fields are typed the way an analyst says them: percentages as
   percentages (roe>18), market cap in crore (mcap>20000), debt/equity as a multiple (de<0.5). */
const SCREEN_FIELDS = {
  pe: 1, pb: 1, fpe: 1, ev_ebitda: 1, dy: 1, chg: 1, r1w: 1, r1m: 1, r3m: 1, r6m: 1, r1y: 1, from_hi: 1, vol_ratio: 1, last: 1, turnover: 1,
  roe: 0.01, opm: 0.01, npm: 0.01, rev_g: 0.01, eps_g: 0.01, mcap: 1e7, de: 100,
};
function screenRule(text) {
  const conds = [], bad = [];
  (text || '').toLowerCase().replace(/and|,/g, ' ').split(/\s+/).filter(Boolean).forEach(tok => {
    const m = /^([a-z_0-9]+)(<=|>=|<|>|=)(-?[\d.]+)$/.exec(tok);
    if (m && SCREEN_FIELDS[m[1]]) conds.push({ f: m[1], op: m[2], v: parseFloat(m[3]) * SCREEN_FIELDS[m[1]], show: `${m[1]} ${m[2]} ${m[3]}` });
    else bad.push(tok);
  });
  return {
    text: conds.map(c => c.show).join('  and  '),
    error: bad.length ? `Not understood: ${bad.join(' ')} — fields: ${Object.keys(SCREEN_FIELDS).join(' ')}` : '',
    test: r => conds.every(c => { const x = r[c.f]; return isNum(x) && (c.op === '<' ? x < c.v : c.op === '>' ? x > c.v : c.op === '<=' ? x <= c.v : c.op === '>=' ? x >= c.v : x === c.v); }),
  };
}
function runScreen(w, a, title) {
  return (async () => {
    const st = w.st.EQS = w.st.EQS || { preset: 'ALL', idx: '', ind: '', where: '' };
    const A = a.map(String);
    for (let i = 0; i < A.length; i++) {
      const k = A[i].toUpperCase();
      if (k === 'WHERE') {
        const j = A.findIndex((x, n) => n > i && x.toUpperCase() === 'IND'), end = j < 0 ? A.length : j;
        st.where = A.slice(i + 1, end).join(' ');
        i = end - 1;
      } else if (k === 'CLEAR') st.where = '';
      else if (PRESETS[k]) st.preset = k;
      else if (k === 'IDX') st.idx = (A[++i] || '').toUpperCase().replace('ALL', '');
      else if (k === 'IND') { st.ind = A.slice(i + 1).join(' ').replace(/^ALL$/i, ''); break; }
      else if (IDXNAME[k]) st.idx = k;
    }
    w.cur.args = [st.preset, 'IDX', st.idx || 'ALL', ...(st.where ? ['WHERE', ...st.where.split(' ')] : []), 'IND', ...(st.ind || 'ALL').split(' ')];
    const rule = screenRule(st.where);
    const u = await uni();
    w.setTabs(Object.entries(PRESETS).map(([c, p]) => ({ label: p[0], cmd: `EQS ${c}`, on: c === st.preset })));
    w.refreshEvery(120);
    if (!uniReady(u)) return UNI_WAIT;
    const inds = [...new Set(u.rows.map(r => r.industry))].sort();
    const p = PRESETS[st.preset];
    let rows = u.rows.filter(r => isNum(r.last) && (!st.idx || r.idx === st.idx) && (!st.ind || r.industry.toLowerCase() === st.ind.toLowerCase()) && p[1](r) && rule.test(r));
    rows = sortRows(rows, w.sort || { key: p[2], dir: p[3] });
    w.setRight(`${rows.length} of ${u.rows.length} · click a column to sort`);
    const sel = (pre, cur, opts) => `<select class="fld" data-pre="${pre}">${opts.map(([v, l]) => `<option value="${esc(v)}"${v.toLowerCase() === (cur || 'ALL').toLowerCase() ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select>`;
    const bar = fields(`<label>Index</label>${sel('EQS IDX', st.idx, [['ALL', 'Nifty 500'], ...Object.entries(IDXNAME)])}<label>Industry</label>${
      sel('EQS IND', st.ind, [['ALL', 'All industries'], ...inds.map(i => [i, i])])}${st.where ? `<label>Rule</label><span class="fld on">${esc(rule.text || st.where)}</span>${fld('clear', 'EQS CLEAR', false)}` : ''}<span class="sp"></span><span class="dim">${rule.error ? esc(rule.error) : esc(title) + ' · EQS WHERE pe<20 roe>18 r1y>0'}</span>`);
    return win => {
      win.body.className = 'body flush';
      win.body.innerHTML = bar + T(ucols(['symbol', 'industry', 'mcap', 'last', 'chg', 'r1m', 'r3m', 'r1y', 'from_hi', 'trend', 'pe', 'pb', 'roe', 'rev_g', 'eps_g']),
        rows.slice(0, 250), { sort: w.sort, sym: r => r.symbol }) + `<div style="padding:0 8px">${fundNote(u)}</div>`;
    };
  })();
}
def('EQS', 'Equity Screening', 'Market', {}, (w, a) => runScreen(w, a, 'Nifty 500 universe'));
def('MEMB', 'Index Members', 'Market', {}, (w, a) => { w.cur.fn = 'EQS'; return runScreen(w, ['ALL', 'IDX', (a[0] || 'N50')], 'Index members'); });

def('CF', 'Exchange Filings', 'Market', {}, async (w, a) => {
  const TABS = [['ALL', 'All'], ['WATCH', 'My watchlist'], ['RES', 'Results'], ['BM', 'Board meetings'], ['CA', 'Corp actions'], ['ANN', 'Announcements'], ['BSE', 'BSE'], ['INS', 'Insider trades']];
  const tab = TABS.some(t => t[0] === (a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'ALL';
  const [d, bf] = await Promise.all([http('/api/filings?limit=200' + (tab === 'WATCH' ? '&watch=true' : tab !== 'ALL' ? '&feed=' + tab : '')), http('/api/backfill').catch(() => null)]);
  w.setTabs(TABS.map(([c, l]) => ({ label: l, cmd: `CF ${c}`, on: c === tab })));
  w.refreshEvery(3);
  const lag = d.median_lag_sec != null ? `median delay ${d.median_lag_sec}s, fastest ${d.fastest_lag_sec}s (${d.lag_samples} filings)` : 'delay not measured yet';
  w.setRight(`NSE read fresh every ~3 seconds · BSE every 30 s · pushed live · ${lag} · ${N(d.stored, 0)} stored${bf ? ' · history ' + (bf.state === 'complete' ? 'complete to 2020' : bf.state === 'running' ? `back to ${bf.cursor} (${bf.percent}%, ~${bf.minutes_left} min left)` : bf.state + (bf.cursor ? ' at ' + bf.cursor : '')) : ''}${d.last_error ? ' · FEED ERROR: ' + d.last_error : ''}`);
  if (!d.items.length) {
    return `<div class="dim">${tab === 'WATCH' ? 'No filings recorded for your watchlist yet.' : 'Nothing recorded yet.'} NSE’s feed only carries the newest items, so the terminal records them from the moment it first ran (${d.stored} stored so far).</div>`;
  }
  return win => { win.body.className = 'body flush'; win.body.innerHTML = filingRows(d, true); };
});

def('EVTS', 'Events Calendar', 'Market', {}, async (w, a) => {
  const TABS = [['ALL', 'All'], ['WATCH', 'My watchlist'], ['RES', 'Results & board meetings'], ['EX', 'Ex-dates']];
  const tab = TABS.some(t => t[0] === (a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'ALL';
  const all = await http('/api/events');
  w.setTabs(TABS.map(([c, l]) => ({ label: l, cmd: `EVTS ${c}`, on: c === tab })));
  w.setRight('From NSE board-meeting and corporate-action filings recorded by this terminal');
  const rows = all.filter(e => tab === 'ALL' || (tab === 'WATCH' && e.watch) || (tab === 'RES' && e.kind !== 'Ex-date') || (tab === 'EX' && e.kind === 'Ex-date'));
  if (!rows.length) return '<div class="dim">No upcoming events recorded for this view yet. The calendar fills as companies file board-meeting notices and corporate actions.</div>';
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = T([{ h: 'Date', v: r => `<span class="${r.date === TODAY ? 'y' : ''}">${esc(r.date)}</span>` },
      { h: 'Company', l: true, v: r => (r.symbol ? `<span class="lnk">${esc(r.symbol)}</span>` : `<span class="dim">${esc(short(r.company, 24))}</span>`) },
      { h: 'Event', l: true, v: r => `<span class="y">${esc(r.kind)}</span>` }, { h: 'Detail', l: true, cls: 'wrap', v: r => esc(r.what) }],
    rows, { sym: r => r.symbol, cls: r => (r.watch ? 'hl' : '') });
  };
});

/* The news wire: every source in one stream, tagged with the companies each headline names. */
const NEWS_TABS = [['ALL', 'All'], ['WATCH', 'My watchlist'], ['MKT', 'Markets'], ['CO', 'Companies'], ['BRK', 'Results & broker calls'],
  ['DEAL', 'IPOs, deals & orders'], ['ECO', 'Economy & policy'], ['GOV', 'Govt & regulators'], ['COM', 'Commodities & FX'], ['GLB', 'Global'],
  ['STUP', 'Startups'], ['HIN', 'Hindi'], ['SOC', 'Telegram & social'], ['X', 'X posts']];
def('N', 'News Wire', 'Market', {}, async (w, a) => {
  const st = w.st.N = w.st.N || { tab: 'ALL', q: '' };
  if (a.length) {
    const first = a[0].toUpperCase();
    if (NEWS_TABS.some(t => t[0] === first)) { st.tab = first; st.q = a.slice(1).join(' '); }
    else if (first === 'CLEAR') st.q = '';
    else st.q = a.join(' ');
  }
  w.cur.args = [st.tab, ...(st.q ? st.q.split(' ') : [])];
  const [d, xs] = await Promise.all([http(`/api/news?cat=${st.tab}&limit=250${st.q ? '&q=' + enc(st.q) : ''}`), http('/api/x/status').catch(() => null)]);
  const xline = xs ? `X feed: ${xs.state}${xs.state === 'live' ? ` · ${xs.handles.length} accounts · ${xs.posts_this_month} of ${xs.cap} posts read this month` : ''}` : '';
  const xnote = xs && xs.state !== 'live' && xs.detail ? `<div class="note" style="padding:4px 8px"><span class="y">The paid X feed is off</span> (the X API needs credits). Free mirrors of X accounts on Telegram and Bluesky are in the <span class="lnk" data-cmd="N SOC">Telegram &amp; social</span> tab — Walter Bloomberg is there. Add channels in data/social_settings.json.</div>` : '';
  w.setTabs(NEWS_TABS.map(([c, l]) => ({ label: l, cmd: `N ${c}`, on: c === st.tab })));
  w.setRight(`${d.sources_ok}/${d.sources_total} sources live · checked every 2 min · ${N(d.stored, 0)} headlines stored`);
  w.refreshEvery(30);
  const today = new Date().toDateString();
  const when = ts => {
    const t = new Date(ts * 1000);
    return t.toDateString() === today ? t.toLocaleTimeString('en-IN', { hour12: false, hour: '2-digit', minute: '2-digit' })
      : t.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' });
  };
  const fresh = ts => Date.now() / 1000 - ts < 900;
  const filter = st.q ? fields(`<label>Filter</label><span class="fld on">${esc(st.q)}</span>${fld('clear', 'N CLEAR', false)}`) : '';
  if (!d.items.length) {
    if (st.tab === 'X') return filter + (xnote || `<div class="dim" style="padding:6px 8px">No posts stored yet. ${esc(xline)}</div>`);
    const why = st.tab === 'WATCH' ? 'No stored headline names a company on your watchlist yet.'
      : d.polls ? 'No headlines match.' : 'The wire is filling for the first time — give it a minute.';
    return filter + `<div class="dim" style="padding:6px 8px">${why}</div>`;
  }
  const rows = d.items.map(i => `<tr class="${fresh(i.ts) ? 'new' : ''}"><td>${esc(when(i.ts))}</td>
    <td class="l"><span class="src ${esc(i.cat)}">${esc(short(i.source, 17))}</span></td>
    <td class="l wrap"><a href="${esc(i.link)}" target="_blank" rel="noopener">${esc(i.title)}</a>${
    i.tags.map(t => ` <span class="tg" data-sym="${esc(t)}">${esc(t)}</span>`).join('')}</td></tr>`).join('');
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = filter + (st.tab === 'X' ? xnote : '') + `<table class="news wire"><tbody>${rows}</tbody></table>
      <div class="note" style="padding:0 8px 6px">Headlines link to the publisher. Amber tags are Nifty 500 companies named in the headline — click one to open it.
      Type  N adani  to filter by a word. ${esc(xline)}</div>`;
  };
});
def('TOP', 'Top News', 'Market', { hidden: true }, (w, a) => FN.N.run(w, a));

def('W', 'Watchlist Monitor', 'Market', {}, async (w, a) => {
  const op = (a[0] || '').toUpperCase(), target = (a[1] || '').toUpperCase();
  let syms = await http('/api/watchlist');
  if ((op === 'ADD' || op === 'DEL') && target) {
    syms = await http('/api/watchlist', jsonOpts('PUT', op === 'ADD' ? [...syms, target] : syms.filter(s => s !== target)));
    w.cur.args = [];
  }
  if (!syms.length) return '<div class="dim">Your watchlist is empty. Add a company with  W ADD SYMBOL  or from its DES page.</div>';
  const [snap, u] = await settle([http('/api/snapshot?symbols=' + syms.map(enc).join(',')), uni()]);
  const fund = Object.fromEntries(((u && u.rows) || []).map(r => [r.symbol, r]));
  const rows = syms.map(s => ({ symbol: s, industry: (fund[s] || {}).industry || '', pe: (fund[s] || {}).pe, mcap: (fund[s] || {}).mcap, ...((snap || {})[s] || {}) }));
  const any = rows.find(r => r.date);
  w.setRight(`Yahoo (delayed)${any ? ' · as of ' + any.date : ''} · W ADD SYMBOL · W DEL SYMBOL`);
  w.refreshEvery(60);
  return T([...ucols(['symbol', 'last', 'chg', 'r1w', 'r1m', 'r3m', 'r1y', 'from_hi', 'trend', 'vol_ratio', 'pe', 'mcap']),
    { h: '', v: r => `<button class="x" data-act="wldel" data-s="${esc(r.symbol)}" title="Remove">×</button>` }],
  sortRows(rows, w.sort, null), { sort: w.sort, sym: r => r.symbol });
});

/* ============================================================ SYSTEM */
def('SECF', 'Security Finder', 'System', { hidden: true }, async (w, a) => {
  const q = a.join(' ');
  const res = await http(`/api/search?q=${enc(q)}`);
  if (!res.length) return `<div class="dim">No NSE security or function matches “${esc(q)}”. Type HELP for the function list.</div>`;
  return `<div class="dim">Securities matching “${esc(q)}”:</div>` + T([{ h: 'Security', v: r => `${esc(r.symbol)} IN Equity` }, { h: 'Name', l: true, v: r => esc(r.name) },
    { h: 'Industry', l: true, v: r => `<span class="dim">${esc(r.industry)}</span>` }], res, { sym: r => r.symbol });
});

/* ================= red flags ================= */
const SEVC = { HIGH: 'dn', MED: 'y', GOOD: 'up' };
const flagCols = withSym => [
  { h: 'Filed', v: r => `<span class="dim">${esc((r.published || '').slice(0, 16))}</span>` },
  ...(withSym ? [{ h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 26))}</span>` }] : []),
  { h: 'Severity', l: true, v: r => `<span class="${SEVC[r.severity] || ''}">${esc(r.severity)}</span>` },
  { h: 'Flag', l: true, v: r => esc(r.label) },
  { h: 'Detail', l: true, cls: 'wrap', v: r => esc(short(r.detail || '', 150)) + (r.link ? ` <a href="${esc(r.link)}" target="_blank" rel="noopener">PDF</a>` : '') },
];

def('FLAG', 'Red Flags', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/flags/${enc(sec.symbol)}`);
  w.setRight(`${d.items.length} on file since 2020`);
  if (!d.items.length) return `<div class="dim">No governance red flags filed by ${esc(sec.symbol)} since 2020: no auditor or CFO exits, rating cuts, defaults, delayed results or qualified opinions on record.</div>`;
  return T(flagCols(false), d.items, { cls: r => (r.severity === 'HIGH' ? 'hl' : '') });
});

def('FLAGS', 'Red Flags Monitor', 'Market', {}, async (w, a) => {
  const tab = ['HIGH', 'ALL', 'MINE'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'HIGH';
  const d = await http(`/api/flags?days=30${tab === 'HIGH' ? '&severity=HIGH' : ''}`);
  w.setTabs([['HIGH', 'Serious, all companies'], ['ALL', 'Everything'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `FLAGS ${c}`, on: c === tab })));
  w.setRight(`last 30 days: ${N(d.last30.HIGH || 0, 0)} serious, ${N(d.last30.MED || 0, 0)} to watch${d.history_done ? '' : ' · scanning history'}`);
  w.refreshEvery(60);
  const rows = tab === 'MINE' ? d.items.filter(r => r.mine) : d.items;
  if (!rows.length) return `<div class="dim">${tab === 'MINE' ? 'No red flags on your names in the last 30 days.' : 'Nothing in the last 30 days.'}</div>`;
  return T(flagCols(true), rows, { sym: r => r.symbol, cls: r => (r.mine ? 'hl' : '') }) +
    '<div class="note" style="padding:4px 8px">Raised the moment the filing lands: auditor resignations, CFO, CEO and company-secretary exits, independent directors leaving early, rating revisions (the rating letter is read for the direction), defaults, fraud, insolvency, forensic audits, delayed results, qualified audit opinions, pledges and penalties. Telegram: every flag on your names, and serious ones for every company.</div>';
});

/* ================= ownership ================= */
const pp = v => (isNum(v) ? `<span class="${v > 0 ? 'up' : v < 0 ? 'dn' : 'dim'}">${v > 0 ? '+' : ''}${v.toFixed(2)}</span>` : DASH);
const crv = v => (isNum(v) ? N(v, v < 100 ? 1 : 0) : DASH);

def('SHP', 'Shareholding & Deals', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/holdings/${enc(sec.symbol)}`);
  const H = d.history || [];
  if (!H.length) return `<div class="dim">NSE has no shareholding filing for ${esc(sec.symbol)} on file yet (companies listed only on BSE are not covered).</div>`;
  w.setRight(`quarter to ${esc(H[0].qe)} · filed ${esc(H[0].broadcast || '')}`);
  const cats = [['promoter', 'Promoters'], ['fpi', 'Foreign portfolio (FPI)'], ['dii', 'Domestic institutions'], ['mf', '  of which mutual funds'], ['insurance', '  of which insurers'], ['retail', 'Retail (up to Rs 2 lakh)'], ['hni', 'Individuals above Rs 2 lakh'], ['public', 'Public total']];
  const qs = H.slice().reverse();
  let h = `<h4>Who owns it, last ${qs.length} quarters <small>% of shares</small></h4><table><thead><tr><th class="l"></th>${qs.map(q => `<th>${esc(q.qe.slice(0, 7))}</th>`).join('')}<th>QoQ</th></tr></thead><tbody>` +
    cats.map(([k, l]) => `<tr><td class="l">${esc(l)}</td>${qs.map(q => `<td>${isNum(q[k]) ? q[k].toFixed(2) : DASH}</td>`).join('')}<td>${pp(d.change && d.change[k + '_chg'])}</td></tr>`).join('') + '</tbody></table>';
  const ch = d.change || {};
  if ((ch.new_holders || []).length || (ch.exited || []).length || (ch.moved || []).length) {
    h += '<h4>Changes among holders above 1%</h4>' + T([{ h: 'Holder', l: true, v: r => esc(r.name) }, { h: 'Now %', v: r => (isNum(r.pct) ? r.pct.toFixed(2) : DASH) }, { h: 'Change', l: true, v: r => r.what }],
      [...(ch.new_holders || []).map(x => ({ ...x, what: '<span class="up">new above 1%</span>' })), ...(ch.moved || []).map(x => ({ ...x, what: pp(x.chg) + ' pp' })),
        ...(ch.exited || []).map(x => ({ name: x.name, pct: null, what: `<span class="dn">no longer above 1% (was ${x.pct.toFixed(2)}%)</span>` }))]);
  }
  h += '<h4>Holders above 1%</h4>' + T([{ h: 'Holder', l: true, v: r => esc(r.name) }, { h: 'Group', l: true, v: r => `<span class="dim">${esc(r.group)}</span>` }, { h: '%', v: r => r.pct.toFixed(2) }], H[0].holders || []);
  if (d.pledges && d.pledges.length) h += '<h4>Promoter pledges</h4>' + T([{ h: 'As of', v: r => esc(r.asof) }, { h: 'Promoter %', v: r => N(r.promoter_pct, 2) }, { h: 'Pledged % of promoter', v: r => N(r.pledged_pct_of_promoter, 2) }, { h: '% of all shares', v: r => N(r.pledged_pct_of_total, 2) }], d.pledges);
  if (d.deals && d.deals.length) h += '<h4>Bulk and block deals</h4>' + T([{ h: 'Date', v: r => esc(r.date) }, { h: 'Kind', v: r => esc(r.kind) }, { h: 'Party', l: true, v: r => esc(r.client) }, { h: 'Side', v: r => `<span class="${r.side === 'BUY' ? 'up' : 'dn'}">${esc(r.side)}</span>` }, { h: 'Shares', v: r => N(r.qty, 0) }, { h: 'Price', v: r => N(r.price) }, { h: 'Rs cr', v: r => crv(r.value_cr) }], d.deals);
  if (d.sast && d.sast.length) h += '<h4>Substantial acquisitions (SAST)</h4>' + T([{ h: 'When', v: r => esc(r.stamp || '') }, { h: 'Acquirer / seller', l: true, v: r => esc(r.acquirer) }, { h: 'Type', l: true, v: r => esc(r.kind || '') }, { h: 'Mode', l: true, v: r => esc(r.mode || '') }, { h: 'Shares', v: r => N(r.shares, 0) }, { h: 'Holding after', v: r => N(r.after_shares, 0) }], d.sast);
  return h;
});

def('OWN', 'Ownership Moves', 'Market', {}, async (w, a) => {
  const tab = ['MOVES', 'PLEDGE', 'DEALS', 'SAST'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'MOVES';
  const d = await http('/api/holdings');
  w.setTabs([['MOVES', 'Shareholding moves'], ['PLEDGE', 'Pledges'], ['DEALS', 'Bulk & block deals'], ['SAST', 'SAST disclosures']].map(([c, l]) => ({ label: l, cmd: `OWN ${c}`, on: c === tab })));
  w.setRight(`${N(d.xbrl_read || 0, 0)} filings read this run${d.queue ? ` · ${N(d.queue, 0)} still to read (your names first)` : ''}${d.error ? ' · ' + esc(d.error) : ''}`);
  w.refreshEvery(120);
  const mine = new Set(d.mine || []);
  if (tab === 'MOVES') {
    if (!d.movers.length) return '<div class="dim">Reading shareholding filings: your names first, then the Nifty 500. Moves appear once two quarters are on file.</div>';
    return T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Qtr', v: r => `<span class="dim">${esc(r.qe.slice(0, 7))}</span>` },
      { h: 'Promoter', v: r => N(r.promoter, 2) }, { h: 'Δ', v: r => pp(r.promoter_chg) }, { h: 'FPI', v: r => N(r.fpi, 2) }, { h: 'Δ', v: r => pp(r.fpi_chg) },
      { h: 'DII', v: r => N(r.dii, 2) }, { h: 'Δ', v: r => pp(r.dii_chg) }, { h: 'MF', v: r => N(r.mf, 2) }, { h: 'Δ', v: r => pp(r.mf_chg) },
      { h: 'New 1%+ holders', l: true, cls: 'wrap', v: r => esc((r.new_holders || []).map(x => `${x.name} ${x.pct.toFixed(1)}%`).join('; ')) }], d.movers,
    { cmd: r => `${r.symbol} SHP`, cls: r => (r.mine ? 'hl' : '') }) + '<div class="note" style="padding:4px 8px">Percentage points, latest quarter against the one before. Your names first, then the biggest moves. Click a row for the full table.</div>';
  }
  if (tab === 'PLEDGE') return T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'As of', v: r => esc(r.asof) }, { h: 'Promoter %', v: r => N(r.promoter_pct, 2) },
    { h: 'Pledged % of promoter', v: r => N(r.pledged_pct_of_promoter, 2), cls: 'heat', style: r => heat(-r.pledged_pct_of_promoter, 60) }, { h: '% of all shares', v: r => N(r.pledged_pct_of_total, 2) }],
  d.pledges, { cmd: r => `${r.symbol} SHP`, cls: r => (mine.has(r.symbol) ? 'hl' : '') });
  if (tab === 'DEALS') return d.deals.length ? T([{ h: 'Date', v: r => esc(r.date) }, { h: 'Kind', v: r => esc(r.kind) }, { h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` },
    { h: 'Party', l: true, v: r => esc(short(r.client, 40)) }, { h: 'Side', v: r => `<span class="${r.side === 'BUY' ? 'up' : 'dn'}">${esc(r.side)}</span>` }, { h: 'Rs cr', v: r => crv(r.value_cr) }, { h: 'Price', v: r => N(r.price) }],
  d.deals, { cmd: r => `${r.symbol} SHP`, cls: r => (mine.has(r.symbol) ? 'hl' : '') }) + '<div class="note" style="padding:4px 8px">Collected from NSE every 15 minutes during the day, from when this was switched on (NSE’s history of past deals is not open).</div>' : '<div class="dim">No deals collected yet: they arrive during market hours.</div>';
  return T([{ h: 'When', v: r => esc(r.stamp || '') }, { h: 'Company', v: r => `<b>${esc(r.symbol || '')}</b>` }, { h: 'Acquirer / seller', l: true, v: r => esc(short(r.acquirer, 40)) },
    { h: 'Type', l: true, v: r => esc(r.kind || '') }, { h: 'Mode', l: true, v: r => esc(r.mode || '') }, { h: 'Shares', v: r => N(r.shares, 0) }], d.sast, { cmd: r => `${r.symbol} SHP`, cls: r => (mine.has(r.symbol) ? 'hl' : '') });
});

/* ================= guidance ================= */
const VERC = { met: 'up', close: 'y', missed: 'dn' };
def('GUID', 'Guidance Tracker', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/guidance/${enc(sec.symbol)}`);
  const r = d.record;
  w.setRight(`${d.calls_read} of ${d.calls} concalls read${d.current ? ' · reading ' + esc(d.current) : ''}`);
  if (!d.calls) return `<div class="dim">No concall transcripts for ${esc(sec.symbol)} in the library. Transcripts are collected for your watchlist, holdings and funnel names (add it with W ADD ${esc(sec.symbol)}).</div>`;
  if (!d.items.length) return `<div class="dim">${d.calls_read < d.calls ? 'The transcripts are queued for reading by your local model; it reads them when no results are waiting.' : 'No numeric guidance found in the transcripts read so far.'}</div>`;
  const head = r.scored ? `<div style="padding:4px 8px"><b>Credibility ${r.credibility}%</b> <span class="dim">· ${r.met} met, ${r.close} close, ${r.missed} missed, of ${r.scored} promises whose period is over and scorable</span></div>` : '<div class="dim" style="padding:4px 8px">No promise has been scored yet: their periods are not over, or the figures are not on file.</div>';
  return head + T([{ h: 'Call', v: x => `<span class="dim">${esc(x.call_date.slice(0, 10))}</span>` }, { h: 'Measure', l: true, v: x => esc(x.metric_label) },
    { h: 'Guided', v: x => `${N(x.low, x.low % 1 ? 1 : 0)}${x.high !== x.low ? '–' + N(x.high, x.high % 1 ? 1 : 0) : ''}${esc(x.unit === 'cr' ? ' cr' : x.unit)}` },
    { h: 'For', v: x => esc(x.period) }, { h: 'Delivered', v: x => (isNum(x.actual) ? N(x.actual, 1) + '%' : DASH) },
    { h: 'Verdict', l: true, v: x => `<span class="${VERC[x.verdict] || 'dim'}">${esc(x.verdict)}</span>` },
    { h: 'Management said', l: true, cls: 'wrap', v: x => `<span class="dim">“${esc(short(x.quote, 170))}”</span>` }], d.items) +
    '<div class="note" style="padding:4px 8px">Read from each transcript by your local model; a promise is kept only if its exact words are in the transcript. Scored against NSE’s filed results once the period is over: met (within 1 point, or 0.5 for margins), close (within 3), or missed. Loan growth, capex and order figures are listed but not scored automatically.</div>';
});

def('GUIDE', 'Guidance Credibility', 'Market', {}, async () => {
  const d = await http('/api/guidance');
  if (!d.items.length) return '<div class="dim">No transcripts in the library yet.</div>';
  return T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Credibility', v: r => (isNum(r.credibility) ? r.credibility + '%' : DASH) },
    { h: 'Met', v: r => r.met }, { h: 'Close', v: r => r.close }, { h: 'Missed', v: r => r.missed }, { h: 'Promises', v: r => r.guidance },
    { h: 'Calls read', v: r => `${r.calls_read}/${r.calls}` },
    { h: 'Latest guidance', l: true, v: r => (r.latest ? esc(`${r.latest.metric} ${r.latest.low}${r.latest.high !== r.latest.low ? '–' + r.latest.high : ''}${r.latest.unit} for ${r.latest.period}`) : DASH) }],
  d.items, { cmd: r => `${r.symbol} GUID` });
});

/* ================= monthly updates ================= */
const mcols = withSym => [
  ...(withSym ? [{ h: 'Company', v: r => `<b>${esc(r.symbol || short(r.company || '', 20))}</b>` }] : []),
  { h: 'Month', v: r => esc(r.month) }, { h: 'Figure', l: true, v: r => esc(r.metric) }, { h: 'Value', v: r => N(r.value, r.value % 1 ? 2 : 0) },
  { h: 'Unit', l: true, v: r => `<span class="dim">${esc(r.unit)}</span>` }, { h: 'YoY', v: r => P(r.yoy, 1) }, { h: 'MoM', v: r => P(r.mom, 1) },
  { h: '', v: r => (r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">PDF</a>` : '') }];
def('MBU', 'Monthly Business Updates', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/monthly/${enc(sec.symbol)}`);
  w.setRight(d.pending ? `${d.pending} updates waiting to be read` : '');
  if (!d.items.length) return `<div class="dim">${d.pending ? 'Updates are queued for reading by your local model.' : `${esc(sec.symbol)} does not file monthly business updates.`}</div>`;
  return T(mcols(false), d.items);
});
def('MBUS', 'Monthly Updates Feed', 'Market', {}, async (w) => {
  const d = await http('/api/monthly');
  w.setRight(d.current ? 'reading ' + esc(d.current) : `${N(d.read || 0, 0)} read this run`);
  w.refreshEvery(120);
  if (!d.items.length) return '<div class="dim">Monthly updates filed in the last 75 days are being read, your names first.</div>';
  return T(mcols(true), d.items, { cmd: r => (r.symbol ? `${r.symbol} MBU` : ''), cls: r => (r.mine ? 'hl' : '') }) +
    '<div class="note" style="padding:4px 8px">Auto sales, steel and cement volumes, disbursements, order books and similar, read by your local model when no results are waiting. Every figure is checked against the line it came from.</div>';
});

/* ================= results season ================= */
def('PEER', 'Peers This Season', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/season/peers/${enc(sec.symbol)}`);
  w.setRight(d.industry ? esc(d.industry) + ' · Nifty 500 peers' : 'not in the Nifty 500');
  return T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Qtr', v: r => `<span class="dim">${esc((r.qe || '').slice(0, 7))}</span>` },
    { h: 'Revenue', v: r => crv(r.revenue) + (r.bank ? ' <span class="dim">NII</span>' : '') }, { h: 'YoY', v: r => P(r.revenue_yoy, 1), cls: 'heat', style: r => heat(r.revenue_yoy, 40) },
    { h: 'EBITDA m', v: r => (isNum(r.ebitda_m) ? N(r.ebitda_m, 1) + '%' : DASH) }, { h: 'PAT', v: r => crv(r.pat) }, { h: 'PAT YoY', v: r => P(r.pat_yoy, 1), cls: 'heat', style: r => heat(r.pat_yoy, 60) },
    { h: 'Verdict', l: true, v: r => esc(r.verdict || '') }, { h: 'Since filing', v: r => P(r.since, 1) }], d.items, { cmd: r => `${r.symbol} RQ`, cls: r => (r.me ? 'hl' : '') });
});

def('SEASON', 'Results Season', 'Market', {}, async (w, a) => {
  const tab = (a[0] || '').toUpperCase() === 'REACT' ? 'REACT' : 'PREVIEW';
  w.setTabs([['PREVIEW', 'Coming up: the bar to beat'], ['REACT', 'How stocks moved after each verdict']].map(([c, l]) => ({ label: l, cmd: `SEASON ${c}`, on: c === tab })));
  if (tab === 'PREVIEW') {
    const d = await http('/api/season/preview?days=21');
    if (!d.items.length) return '<div class="dim">No results meetings announced for the next three weeks.</div>';
    return T([{ h: 'Date', v: r => esc(r.date) }, { h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 26))}</span>` },
      { h: 'Qtr', v: r => `<span class="dim">${esc((r.quarter || '').slice(0, 7))}</span>` },
      { h: 'Revenue a year ago', v: r => crv(r.revenue_year_ago ?? r.nii_year_ago) }, { h: 'Trend YoY', v: r => P(r.revenue_trend_yoy ?? r.nii_trend_yoy, 1) },
      { h: 'Revenue to beat', v: r => `<b>${crv(r.revenue_bar ?? r.nii_bar)}</b>` }, { h: 'PAT to beat', v: r => `<b>${crv(r.pat_bar)}</b>` },
      { h: 'EBITDA m last', v: r => (isNum(r.ebitda_m_last) ? N(r.ebitda_m_last, 1) + '%' : DASH) }],
    d.items, { cmd: r => (r.symbol ? `${r.symbol} PEER` : ''), cls: r => (r.mine ? 'hl' : '') }) +
      '<div class="note" style="padding:4px 8px">₹ crore. The bar is last year’s same quarter grown at the company’s own average growth of its last four quarters: report above it and the result is ahead of its own trend. Blank where NSE has no filed history (mostly SME and BSE-only companies).</div>';
  }
  const d = await http('/api/season/reactions');
  const body = T([{ h: 'Verdict', l: true, v: r => `<b>${esc(r.label)}</b>` }, { h: 'Results', v: r => r.n }, { h: 'Day 1 avg', v: r => P(r.avg_day1, 2) },
    { h: 'Day 1 up', v: r => (isNum(r.up_day1) ? r.up_day1 + '%' : DASH) }, { h: 'Day 2 avg', v: r => P(r.avg_day2, 2) }, { h: 'Day 5 avg', v: r => P(r.avg_day5, 2) },
    { h: 'Day 5 up', v: r => (isNum(r.up_day5) ? r.up_day5 + '%' : DASH) }], d.stats);
  return body + '<div class="note" style="padding:4px 8px">Close-to-close moves from the last close before each result was filed. Fills in as each result is a day, two days and five days old; after one full season this shows which verdicts the market actually rewards.</div>' +
    '<h4>Each result</h4>' + T([{ h: 'Filed', v: r => `<span class="dim">${esc(r.filed.slice(0, 16))}</span>` }, { h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Verdict', l: true, v: r => esc(r.label) },
      { h: 'Day 1', v: r => P(r.move0, 1) }, { h: 'Day 2', v: r => P(r.move1, 1) }, { h: 'Day 5', v: r => P(r.move5, 1) }], d.items.slice(0, 150), { cmd: r => `${r.symbol} RQ` });
});

/* ================= valuation bands ================= */
function bandChart(b) {
  const s = b.series || [];
  if (s.length < 5) return '';
  const W = 640, H = 170, pad = 4;
  const lo = Math.min(...s.map(x => x[1])), hi = Math.max(...s.map(x => x[1]));
  const y = v => H - pad - ((v - lo) / ((hi - lo) || 1)) * (H - 2 * pad);
  const x = i => pad + i / (s.length - 1) * (W - 2 * pad);
  const line = s.map((p, i) => `${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ');
  const hl = (v, c, label) => `<line x1="0" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="${c}" stroke-dasharray="4 4" stroke-width="1"/><text x="${W - 2}" y="${y(v) - 3}" fill="${c}" font-size="10" text-anchor="end">${label} ${v}</text>`;
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px;height:auto;display:block;margin:4px 8px">${hl(b.p90, 'var(--dn)', '90th')}${hl(b.median, 'var(--dim)', 'median')}${hl(b.p10, 'var(--up)', '10th')}<polyline fill="none" stroke="var(--amber)" stroke-width="1.5" points="${line}"/></svg>`;
}
def('VBAND', 'Valuation Band', 'Company', { sec: true }, async (w, a, sec) => {
  const b = await http(`/api/valuation/${enc(sec.symbol)}`);
  if (!b.ok) return `<div class="dim">${esc(b.reason || 'Not enough history.')}</div>`;
  w.setRight(`P/E on trailing EPS filed with NSE (${esc(b.basis)}) · ${b.years} years`);
  return `<div style="padding:4px 8px"><b>P/E ${b.pe}x</b> · ${b.percentile}th percentile of its own ${b.years}-year range (${esc(b.zone)})${isNum(b.rerating) ? ` · ${b.rerating > 0 ? 're-rated up' : b.rerating < 0 ? 'de-rated' : 'unchanged'} ${Math.abs(b.rerating)} percentile points over the year` : ''}</div>` +
    bandChart(b) + KV([['Now', `${b.pe}x`], ['Low / 10th', `${b.min}x / ${b.p10}x`], ['Median', `${b.median}x`], ['90th / High', `${b.p90}x / ${b.max}x`], ['Trailing EPS', `₹${b.ttm_eps}`], ['A year ago', isNum(b.pe_year_ago) ? `${b.pe_year_ago}x (${b.percentile_year_ago}th percentile)` : DASH]]) +
    '<div class="note" style="padding:4px 8px">Weekly price against the trailing four quarters of EPS as filed with NSE, each quarter counted from about six weeks after it ended (when results are out). The band grows as more quarters are collected.</div>';
});
def('VBANDS', 'Re-rating Monitor', 'Market', {}, async () => {
  const d = await http('/api/valuation');
  if (!d.items.length) return '<div class="dim">Bands are being built: your names first, then every company with eight quarters of filed EPS.</div>';
  return T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'P/E', v: r => X(r.pe) }, { h: 'Median', v: r => X(r.median) }, { h: 'Range', v: r => `${r.min}–${r.max}x` },
    { h: 'Percentile', v: r => r.percentile + '%', cls: 'heat', style: r => heat(50 - r.percentile, 50) }, { h: 'Year ago', v: r => (isNum(r.percentile_year_ago) ? r.percentile_year_ago + '%' : DASH) },
    { h: 'Re-rating', v: r => (isNum(r.rerating) ? `<span class="${r.rerating > 0 ? 'up' : r.rerating < 0 ? 'dn' : ''}">${r.rerating > 0 ? '+' : ''}${r.rerating}</span>` : DASH) },
    { h: 'Zone', l: true, v: r => esc(r.zone) }, { h: 'Years', v: r => r.years }], d.items, { cmd: r => `${r.symbol} VBAND`, cls: r => (r.mine ? 'hl' : '') });
});

/* ================= thesis breakers ================= */
const brkTable = (items, withSym) => T([...(withSym ? [{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }] : []),
  { h: 'Breaks if', l: true, v: r => `${esc(r.label)} ${esc(r.op)} ${r.value}${esc(r.unit === 'Rs' ? '' : r.unit)}` },
  { h: 'Now', v: r => (isNum(r.last_value) ? N(r.last_value, 2) : DASH) }, { h: 'As of', l: true, v: r => `<span class="dim">${esc(r.last_asof || '')}</span>` },
  { h: 'State', l: true, v: r => `<span class="${r.state === 'BROKEN' ? 'dn' : r.state === 'holding' ? 'up' : 'dim'}">${esc(r.state || 'checking')}</span>` },
  { h: 'Note', l: true, v: r => esc(r.note || '') }, { h: '', v: r => `<span class="lnk" data-act="brkdel" data-id="${r.id}">remove</span>` }], items, { cls: r => (r.state === 'BROKEN' ? 'hl' : '') });
const BRK_HELP = m => `<div class="note" style="padding:4px 8px">Add one with the command line: <span class="y">BRK ADD ebitda_m &lt; 18 margin thesis</span> (on a loaded company) or <span class="y">BRKS ADD SBIN pledge &gt; 5</span>. Measures: ${Object.entries(m).map(([k, v]) => `<span class="y">${esc(k)}</span> ${esc(v)}`).join(' · ')}. Checked on every new result, shareholding and pledge filing, and every 15 minutes; Telegram tells you when one breaks or recovers.</div>`;
async function brkAdd(sym, rest) {
  const m = rest.join(' ').match(/^(\S+)\s*(<=|>=|<|>)\s*(-?[\d.]+)\s*(.*)$/);
  if (!m) throw new Error('Write it as: measure < value [note], e.g. ebitda_m < 18 margins are the thesis');
  return http('/api/breakers', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ symbol: sym, metric: m[1], op: m[2], value: +m[3], note: m[4] }) });
}
def('BRK', 'Thesis Breakers', 'Company', { sec: true }, async (w, a, sec) => {
  if ((a[0] || '').toUpperCase() === 'ADD') { await brkAdd(sec.symbol, a.slice(1)); w.cur.args = []; }
  const d = await http(`/api/breakers?symbol=${enc(sec.symbol)}`);
  return (d.items.length ? brkTable(d.items, false) : `<div class="dim">No thesis breakers set for ${esc(sec.symbol)}.</div>`) + BRK_HELP(d.metrics);
});
def('BRKS', 'All Thesis Breakers', 'Market', {}, async (w, a) => {
  if ((a[0] || '').toUpperCase() === 'ADD' && a[1]) { await brkAdd(a[1].toUpperCase(), a.slice(2)); w.cur.args = []; }
  const d = await http('/api/breakers');
  w.refreshEvery(300);
  return (d.items.length ? brkTable(d.items, true) : '<div class="dim">No thesis breakers set yet.</div>') + BRK_HELP(d.metrics);
});
ACT.brkdel = async (w, el) => { await http(`/api/breakers/${el.dataset.id}`, { method: 'DELETE' }); w.go(w.sec, w.cur.fn, [], false, true); };

/* ================= insider trades ================= */
const DIRC = { BUY: 'up', SELL: 'dn', PLEDGE: 'y' };
const insCols = withSym => [
  { h: 'Disclosed', v: r => `<span class="dim">${esc((r.disclosed || '').slice(0, 16))}</span>` },
  ...(withSym ? [{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }] : []),
  { h: 'Person', l: true, v: r => esc(short(r.person || '', 34)) }, { h: 'Who', l: true, v: r => `<span class="dim">${esc(short(r.category || '', 22))}</span>` },
  { h: 'Trade', v: r => `<span class="${DIRC[r.dir] || ''}">${esc(r.dir)}</span>` }, { h: 'How', l: true, v: r => `<span class="dim">${esc(short(r.mode || '', 18))}</span>` },
  { h: 'Shares', v: r => N(r.qty, 0) }, { h: 'Rs cr', v: r => (isNum(r.value_cr) ? N(r.value_cr, 2) : DASH) },
  { h: 'Stake before → after', v: r => (isNum(r.before_pct) && isNum(r.after_pct) ? `${N(r.before_pct, 2)} → ${N(r.after_pct, 2)}%` : DASH) },
  { h: 'Traded', l: true, v: r => `<span class="dim">${esc(r.traded_from || '')}${r.traded_to && r.traded_to !== r.traded_from ? ' – ' + esc(r.traded_to) : ''}</span>` }];
def('INS', 'Insider Trades', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/insider/${enc(sec.symbol)}`);
  if (!d.items.length) return `<div class="dim">No insider-trading disclosures on file for ${esc(sec.symbol)} yet (your names are read every hour, the Nifty 500 every six).</div>`;
  return T(insCols(false), d.items, { cls: r => (r.dir === 'BUY' && /promoter|director/i.test(r.category || '') ? 'hl' : '') });
});
def('INSIDER', 'Insider Trades Monitor', 'Market', {}, async (w, a) => {
  const tab = ['NET', 'ALL', 'MINE'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'NET';
  const d = await http('/api/insider?days=30');
  w.setTabs([['NET', 'Net promoter & director buying'], ['ALL', 'Every disclosure'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `INSIDER ${c}`, on: c === tab })));
  w.setRight(`last 30 days · ${N(d.symbols_read || 0, 0)} companies read this run${d.error ? ' · ' + esc(d.error) : ''}`);
  w.refreshEvery(300);
  if (tab === 'NET') return d.net.length ? T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Name', l: true, v: r => `<span class="dim">${esc(short(r.company || '', 30))}</span>` },
    { h: 'Bought Rs cr', v: r => N(r.bought_cr, 2) }, { h: 'Sold Rs cr', v: r => N(r.sold_cr, 2) },
    { h: 'Net Rs cr', v: r => `<b class="${r.net_cr > 0 ? 'up' : r.net_cr < 0 ? 'dn' : ''}">${r.net_cr > 0 ? '+' : ''}${N(r.net_cr, 2)}</b>` }, { h: 'Trades', v: r => r.trades }],
  d.net, { cmd: r => `${r.symbol} INS`, cls: r => (r.mine ? 'hl' : '') }) + '<div class="note" style="padding:4px 8px">Promoters, promoter group, directors and key managerial staff only, market trades with a stated value. Your names first.</div>'
    : '<div class="dim">Insider disclosures are being collected: your names first, then the Nifty 500.</div>';
  const rows = tab === 'MINE' ? d.items.filter(r => r.mine) : d.items;
  return rows.length ? T(insCols(true), rows, { cmd: r => `${r.symbol} INS`, cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">Nothing yet.</div>';
});

/* ================= order wins and MoUs ================= */
const ordCols = withSym => [
  { h: 'Filed', v: r => `<span class="dim">${esc((r.filed || '').slice(0, 16))}</span>` },
  ...(withSym ? [{ h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 24))}</span>` }] : []),
  { h: 'Type', v: r => (r.kind === 'MOU' ? '<span class="y">MoU</span>' : 'Order') },
  { h: 'Value Rs cr', v: r => (isNum(r.value_cr) ? `<b>${N(r.value_cr, r.value_cr < 100 ? 1 : 0)}</b>` : '<span class="dim">not stated</span>') },
  { h: '% of annual revenue', v: r => (isNum(r.ratio) ? `<b>${N(r.ratio, 1)}%</b>` : DASH), cls: 'heat', style: r => heat(r.ratio, 30) },
  { h: 'Revenue (4Q) Rs cr', v: r => (isNum(r.ttm_rev_cr) ? N(r.ttm_rev_cr, 0) : DASH) },
  { h: 'From the filing', l: true, cls: 'wrap', v: r => `<span class="dim">${esc(short(r.snippet || '', 150))}</span> ${r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">PDF</a>` : ''}` }];
def('ORD', 'Order Wins & MoUs', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/orders/${enc(sec.symbol)}`);
  if (!d.items.length) return `<div class="dim">No order wins or MoUs filed by ${esc(sec.symbol)} in the last 60 days.</div>`;
  const tot = d.items.filter(r => r.kind !== 'MOU' && isNum(r.value_cr)).reduce((s, r) => s + r.value_cr, 0);
  return `<div style="padding:4px 8px">Orders announced in the last 60 days: <b>Rs ${N(tot, 0)} cr</b></div>` + T(ordCols(false), d.items);
});
def('ORDERS', 'Order Wins & MoUs Monitor', 'Market', {}, async (w, a) => {
  const tab = ['BIG', 'ALL', 'MOU', 'MINE'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'BIG';
  const d = await http('/api/orders?days=60');
  w.setTabs([['BIG', 'Biggest against revenue'], ['ALL', 'Newest first'], ['MOU', 'MoUs'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `ORDERS ${c}`, on: c === tab })));
  w.setRight(`last 60 days · ${N(d.read || 0, 0)} read this run`);
  w.refreshEvery(120);
  let rows = d.items;
  if (tab === 'BIG') rows = rows.filter(r => r.kind !== 'MOU' && isNum(r.ratio)).sort((x, y) => y.ratio - x.ratio);
  if (tab === 'MOU') rows = rows.filter(r => r.kind === 'MOU');
  if (tab === 'MINE') rows = rows.filter(r => r.mine);
  return (rows.length ? T(ordCols(true), rows, { cmd: r => (r.symbol ? `${r.symbol} ORD` : ''), cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">Nothing yet.</div>') +
    '<div class="note" style="padding:4px 8px">Each filing is opened and the order value read from the sentence that names the order (dollar amounts converted at the day’s rupee rate). The ratio is the order against the last four quarters’ revenue filed with NSE. Telegram sends every order win and MoU as it is filed.</div>';
});

/* ================= fund raising and dilution ================= */
const fundCols = withSym => [
  { h: 'Filed', v: r => `<span class="dim">${esc((r.filed || '').slice(0, 16))}</span>` },
  ...(withSym ? [{ h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 22))}</span>` }] : []),
  { h: 'Kind', l: true, v: r => esc(r.kind) }, { h: 'Stage', l: true, v: r => `<span class="dim">${esc(r.stage)}</span>` },
  { h: 'Shares', v: r => N(r.shares, 0) }, { h: 'Price', v: r => N(r.price) }, { h: 'Rs cr', v: r => (isNum(r.amount_cr) ? N(r.amount_cr, 0) : DASH) },
  { h: 'Dilution', v: r => (isNum(r.dilution_pct) ? N(r.dilution_pct, 1) + '%' : DASH), cls: 'heat', style: r => heat(-(r.dilution_pct || 0), 15) },
  { h: 'Promoter', v: r => (r.promoter ? '<span class="y">yes</span>' : '') },
  { h: 'Detail', l: true, cls: 'wrap', v: r => `<span class="dim">${esc(short(r.detail || '', 140))}</span>` }];
def('FUND', 'Fund Raising & Dilution', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/funding/${enc(sec.symbol)}`);
  return d.items.length ? T(fundCols(false), d.items) : `<div class="dim">No fund raising filed by ${esc(sec.symbol)} in the last year.</div>`;
});
def('FUNDING', 'Fund Raising Monitor', 'Market', {}, async (w, a) => {
  const tab = ['ALL', 'PROMOTER', 'MINE'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'ALL';
  const d = await http('/api/funding?days=90');
  w.setTabs([['ALL', 'All, last 90 days'], ['PROMOTER', 'Promoter warrants & preferential'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `FUNDING ${c}`, on: c === tab })));
  let rows = d.items;
  if (tab === 'PROMOTER') rows = rows.filter(r => r.promoter);
  if (tab === 'MINE') rows = rows.filter(r => r.mine);
  return (rows.length ? T(fundCols(true), rows, { cmd: r => (r.symbol ? `${r.symbol} FUND` : ''), cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">Nothing yet.</div>') +
    '<div class="note" style="padding:4px 8px">QIPs, preferential issues, warrants, rights issues and conversions, read from the filings (ESOP and bonus allotments left out). Dilution is new shares against shares already in issue, for Nifty 500 companies.</div>';
});

/* ================= US layer ================= */
def('US', 'US Moves for India', 'Market', {}, async (w) => {
  const d = await http('/api/us');
  w.refreshEvery(900);
  const adr = d.adrs.length ? T([{ h: 'ADR', v: r => `<b>${esc(r.adr)}</b>` }, { h: 'NSE', v: r => esc(r.symbol) }, { h: 'ADR $', v: r => N(r.adr_close) }, { h: 'Overnight', v: r => P(r.adr_chg, 2) },
    { h: 'Implied Rs', v: r => N(r.implied_inr) }, { h: 'NSE close', v: r => N(r.nse_close) }, { h: 'Premium', v: r => P(r.premium_pct, 1) },
    { h: 'ADR date', l: true, v: r => `<span class="dim">${esc(r.adr_date)} · ${r.ratio} share${r.ratio > 1 ? 's' : ''} per ADR · Rs ${r.usdinr}/$</span>` }], d.adrs, { cmd: r => `${r.symbol} DES` }) : '<div class="dim">ADR prices unavailable right now.</div>';
  const fda = d.fda.length ? T([{ h: 'Reported', v: r => esc(r.reported) }, { h: 'Company', v: r => (r.symbol ? `<b>${esc(r.symbol)}</b>` : '') }, { h: 'Firm', l: true, v: r => esc(short(r.firm || '', 34)) },
    { h: 'Class', v: r => `<span class="${r.classification === 'Class I' ? 'dn' : r.classification === 'Class II' ? 'y' : ''}">${esc(r.classification || '')}</span>` },
    { h: 'Reason', l: true, cls: 'wrap', v: r => esc(short(r.reason || '', 120)) }, { h: 'Product', l: true, cls: 'wrap', v: r => `<span class="dim">${esc(short(r.product || '', 90))}</span>` }],
  d.fda, { cmd: r => (r.symbol ? `${r.symbol} DES` : ''), cls: r => (r.symbol ? 'hl' : '') }) : '<div class="dim">No FDA recalls by Indian firms on file.</div>';
  return `<h4>Indian ADRs overnight <small>what New York did to the price of the NSE share</small></h4>${adr}<h4>US FDA drug recalls by Indian firms <small>openFDA · listed companies highlighted · Telegram alerts for listed companies</small></h4>${fda}`;
});

/* ================= company copilot ================= */
function copilotScreen(kind, title, intro) {
  return async (w, a, sec) => {
    const key = 'CO_' + kind;
    const st = w.st[key] = (w.st[key] && w.st[key].sym === sec.symbol) ? w.st[key] : { sym: sec.symbol, job: null };
    let msg = '';
    if (kind === 'CHAT' && (a[0] || '').toUpperCase() === 'Q' && a[1]) {
      w.cur.args = [];
      try { st.job = (await http('/api/copilot', jsonOpts('POST', { kind, symbol: sec.symbol, question: a.slice(1).join(' ') }))).job; }
      catch (e) { msg = `<div class="err">${esc(e.message)}</div>`; }
    } else if (kind !== 'CHAT' && (a[0] || '').toUpperCase() === 'RUN') {
      w.cur.args = [];
      try { st.job = (await http('/api/copilot', jsonOpts('POST', { kind, symbol: sec.symbol }))).job; }
      catch (e) { msg = `<div class="err">${esc(e.message)}</div>`; }
    }
    const [past, fast] = await Promise.all([http(`/api/ai/history?src=${enc('co:' + sec.symbol + ':' + kind)}`), http('/api/ai/fast').catch(() => ({}))]);
    w.setRight(fast.enabled ? `fast mode: ${esc(fast.model || '')}` : 'local model (fast mode off: see AI)');
    const md = t => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/^#+\s*(.+)$/gm, '<b class="y">$1</b>').replace(/\n/g, '<br>');
    const pastHtml = past.filter(p => !st.job || p.id !== st.job).slice(0, 8).map(p => `<div class="ai-q">${esc(kind === 'CHAT' ? 'Q: ' + p.question : new Date(p.ts * 1000).toLocaleString('en-IN', { hour12: false }))}</div><div class="ai-a">${md(p.answer)}</div><div class="note">${esc(p.model)} · ${p.seconds}s</div>`).join('');
    const control = kind === 'CHAT'
      ? `<div style="margin:6px 0"><input class="in wide" data-run="${kind} Q" placeholder="Ask anything about ${esc(sec.symbol)}: e.g. Is management delivering on its margin guidance? What changed in ownership? Any governance concerns?" autocomplete="off"></div>`
      : `<div style="margin:6px 0"><button class="fld" data-cmd="${kind} RUN">${esc(title)} for ${esc(sec.symbol)}</button></div>`;
    return win => {
      win.body.innerHTML = msg + `<div class="note" style="padding:2px 0 4px">${intro}</div>` + control + '<div class="ai-live"></div>' + pastHtml;
      const live = $('.ai-live', win.body);
      if (!st.job) return;
      let stopped = false;
      const tick = async () => {
        if (stopped) return;
        let j;
        try { j = await http(`/api/ai/job/${st.job}`); } catch (e) { live.innerHTML = `<div class="err">${esc(e.message)}</div>`; return; }
        live.innerHTML = (kind === 'CHAT' ? `<div class="ai-q">Q: ${esc(j.question)}</div>` : '') + (j.state === 'error' ? `<div class="err">${esc(j.error)}</div>`
          : `<div class="ai-a">${md(j.answer) || '<span class="dim">…</span>'}</div><div class="note">${j.state === 'done' ? `${esc(j.model || '')} · ${j.seconds}s` : `${esc(j.stage)} · ${Math.round(Date.now() / 1000 - j.started)}s`}</div>`);
        if (j.state === 'running') setTimeout(tick, 700);
      };
      tick();
      win.cleanup = () => { stopped = true; };
    };
  };
}
def('CHAT', 'Ask the Company', 'Company', { sec: true }, copilotScreen('CHAT', 'Ask', 'Answers from everything the terminal holds on this company: official results, guidance record, red flags, ownership, orders, insider trades, fund raising, monthly updates, valuation band, recent filings and the latest concall. Each point cites its source. Research support, not investment advice.'));
def('PREP', 'Concall Prep', 'Company', { sec: true }, copilotScreen('PREP', 'Write the questions', '15–20 questions for the next earnings call, each tied to something specific: a missed or met guidance number, a margin move, a red flag, an ownership change, an order, a fund raise or what management said last time.'));
def('CCDIFF', 'What Changed in the Concall', 'Company', { sec: true }, copilotScreen('DIFF', 'Compare the last two concalls', 'Guidance raised, cut, reiterated or dropped; new topics; topics that went quiet; shifts in tone on demand, margins, capex and risks; and the three changes that matter most.'));

/* ================= super-investors, unusual volume, results today ================= */
def('GURU', 'Super-Investors', 'Market', {}, async (w, a) => {
  const arg = (a[0] || '').toUpperCase();
  if (arg && !['BOARD', 'DEALS', 'CROWD', 'MINE'].includes(arg)) {
    const name = a.join(' ');
    const d = await http(`/api/guru/${enc(name)}`);
    w.setRight(`${esc(name)} · 1%+ holdings from the latest shareholding filings`);
    return d.items.length ? T([{ h: 'Company', l: true, v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Quarter', v: r => `<span class="dim">${esc(r.qe)}</span>` },
      { h: 'Stake', v: r => (isNum(r.pct) ? N(r.pct, 2) + '%' : DASH) }, { h: 'Before', v: r => (isNum(r.prev_pct) ? N(r.prev_pct, 2) + '%' : DASH) },
      { h: 'Change', l: true, v: r => ({ NEW: '<span class="up">new</span>', UP: '<span class="up">added</span>', DOWN: '<span class="dn">cut</span>', EXIT: '<span class="dn">below 1% now</span>', SAME: '<span class="dim">same</span>' }[r.change] || '<span class="dim">no earlier list</span>') }],
    d.items, { cmd: r => `${r.symbol} SHP` }) : `<div class="dim">No 1%+ holdings on file for ${esc(name)}.</div>`;
  }
  const tab = arg || 'BOARD';
  const d = await http('/api/guru');
  w.setTabs([['BOARD', 'Who did what'], ['DEALS', 'Bulk & block deals'], ['CROWD', 'Held by several'], ['MINE', 'In my names']].map(([c, l]) => ({ label: l, cmd: `GURU ${c}`, on: c === tab })));
  w.setRight(`${d.names.length} investors tracked · list in data/gurus.json`);
  const L = xs => xs.map(s => `<span class="lnk" data-cmd="${esc(s)} SHP">${esc(s)}</span>`).join(', ');
  if (tab === 'DEALS') return d.deals.length ? T([{ h: 'Date', v: r => `<span class="dim">${esc(r.date)}</span>` }, { h: 'Investor', l: true, v: r => `<b>${esc(r.guru)}</b>` },
    { h: '', l: true, v: r => `<span class="${/buy|purchase/i.test(r.side) ? 'up' : 'dn'}">${esc((r.side || '').toLowerCase())}</span>` }, { h: 'Company', l: true, v: r => esc(r.symbol) },
    { h: 'Rs cr', v: r => N(r.value_cr, 1) }, { h: 'Price', v: r => N(r.price) }, { h: 'Kind', l: true, v: r => `<span class="dim">${esc(r.kind)}</span>` }], d.deals, { cmd: r => `${r.symbol} SHP` }) : '<div class="dim">No bulk or block deals by tracked investors in the last 90 days.</div>';
  if (tab === 'CROWD') return T([{ h: 'Company', l: true, v: r => `<b>${esc(r[0])}</b>` }, { h: 'Held by', l: true, v: r => esc(r[1].join(', ')) }], d.crowd, { cmd: r => `${r[0]} SHP` });
  if (tab === 'MINE') return d.mine.length ? T([{ h: 'Company', l: true, v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Held by', l: true, v: r => esc(r.gurus.join(', ')) }], d.mine, { cmd: r => `${r.symbol} SHP` }) : '<div class="dim">None of the tracked investors hold 1% or more of your names.</div>';
  return T([{ h: 'Investor', l: true, v: r => `<span class="lnk" data-cmd="GURU ${esc(r.guru)}"><b>${esc(r.guru)}</b></span>` }, { h: 'Cos', v: r => N(r.companies, 0) },
    { h: 'New', l: true, cls: 'wrap', v: r => L(r.new) }, { h: 'Added', l: true, cls: 'wrap', v: r => L(r.up) }, { h: 'Cut', l: true, cls: 'wrap', v: r => L(r.down) },
    { h: 'Exited', l: true, cls: 'wrap', v: r => L(r.exit) }, { h: 'Deals 90d', v: r => (r.deals ? N(r.deals, 0) : '') }], d.board) +
    '<div class="note" style="padding:4px 8px">From the 1%+ holder lists in each company’s shareholding filing, compared with the quarter before where both are on file, plus bulk and block deals. Telegram: any deal by these investors, and any new 1% holding. Click a name for the full list.</div>';
});
def('VOLX', 'Unusual Volume', 'Market', {}, async (w, a) => {
  const d = await http('/api/volx');
  w.setRight(`volume against the usual day, scaled to the time of day (${Math.round(d.pace * 100)}% of the session gone) · Telegram for your names at 3x`);
  w.refreshEvery(120);
  return d.items.length ? T([{ h: 'Company', l: true, v: r => `<b>${esc(r.symbol)}</b> <span class="dim">${esc(short(r.industry || '', 16))}</span>` },
    { h: 'Volume x', v: r => `<b class="y">${N(r.vol_x, 1)}x</b>` }, { h: 'Day', v: r => P(r.chg, 2), cls: 'heat', style: r => heat(r.chg, 8) },
    { h: 'Rs cr', v: r => N(r.turnover, 0) }, { h: 'From 52W high', v: r => P(r.from_hi, 1) },
    { h: 'Likely reason', l: true, cls: 'wrap', v: r => `<span class="dim">${esc(r.why)}</span>` }], d.items, { cmd: r => `${r.symbol} CN`, cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">Nothing trading at 2.5x its usual volume right now.</div>';
});
def('RESDAY', 'Results Today', 'Market', {}, async (w) => {
  const d = await http('/api/resday');
  w.setRight('board meetings on results today, from company intimations · your names get the bar on Telegram at 08:40');
  return d.items.length ? T([{ h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 30))}</span>` }],
    d.items, { cmd: r => (r.symbol ? `${r.symbol} PEER` : ''), cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">No results board meetings found for today.</div>';
});

/* ================= capex & acquisitions, management, why it moved ================= */
const growCols = withSym => [
  { h: 'Filed', v: r => `<span class="dim">${esc((r.filed || '').slice(0, 16))}</span>` },
  ...(withSym ? [{ h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 22))}</span>` }] : []),
  { h: 'What', l: true, v: r => `<span class="${r.kind === 'CAPEX' ? 'up' : 'y'}">${esc(r.what || r.kind)}</span>` },
  { h: 'Rs cr', v: r => (isNum(r.value_cr) ? N(r.value_cr, 0) : DASH) },
  { h: '% of revenue', v: r => (isNum(r.ratio) ? N(r.ratio, 1) + '%' : DASH), cls: 'heat', style: r => heat(r.ratio || 0, 40) },
  { h: 'Filing', l: true, cls: 'wrap', v: r => `<span class="dim">${esc(short(r.summary || '', 150))}</span>${r.link ? ` <a href="${esc(r.link)}" target="_blank" rel="noopener">pdf</a>` : ''}` }];
def('GROW', 'Capex & Acquisitions', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/growth/${enc(sec.symbol)}`);
  if (!d.items.length) return `<div class="dim">No capex, plant commissioning or acquisition filed by ${esc(sec.symbol)} in the last 60 days.</div>`;
  return T(growCols(false), d.items);
});
def('GROWTH', 'Capex & Acquisitions Monitor', 'Market', {}, async (w, a) => {
  const tab = ['BIG', 'CAPEX', 'ACQ', 'MINE'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'BIG';
  const d = await http('/api/growth?days=60');
  w.setTabs([['BIG', 'Biggest against revenue'], ['CAPEX', 'Capex & commissioning'], ['ACQ', 'Acquisitions & mergers'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `GROWTH ${c}`, on: c === tab })));
  w.setRight(`last 60 days · ${N(d.read || 0, 0)} read this run`);
  w.refreshEvery(120);
  let rows = d.items;
  if (tab === 'BIG') rows = rows.filter(r => isNum(r.ratio) || isNum(r.value_cr)).sort((x, y) => (y.ratio || 0) - (x.ratio || 0) || (y.value_cr || 0) - (x.value_cr || 0));
  if (tab === 'CAPEX' || tab === 'ACQ') rows = rows.filter(r => r.kind === tab);
  if (tab === 'MINE') rows = rows.filter(r => r.mine);
  return (rows.length ? T(growCols(true), rows, { cmd: r => (r.symbol ? `${r.symbol} GROW` : ''), cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">Nothing yet (the reader works back through 60 days of filings).</div>') +
    '<div class="note" style="padding:4px 8px">New capacity, plant commissioning, commercial production, acquisitions, mergers and business transfers. Each filing is opened and the amount read where it is stated, then set against the last four quarters’ revenue. Telegram: anything on your names, elsewhere only when it is 10% of revenue or Rs 500 crore and up.</div>';
});
const mgmtCols = withSym => [
  { h: 'Filed', v: r => `<span class="dim">${esc((r.published || '').slice(0, 10))}</span>` },
  ...(withSym ? [{ h: 'Company', l: true, v: r => (r.symbol ? `<b>${esc(r.symbol)}</b> ` : '') + `<span class="dim">${esc(short(r.company || '', 20))}</span>` }] : []),
  { h: 'Role', l: true, v: r => (r.senior ? `<b>${esc(r.role_label)}</b>` : esc(r.role_label)) },
  { h: '', l: true, v: r => (r.action === 'IN' ? '<span class="up">appointed</span>' : r.action === 'OUT' ? '<span class="dn">left</span>' : '<span class="y">changed</span>') },
  { h: 'Person', l: true, v: r => esc(r.person || '') },
  { h: 'Filing', l: true, cls: 'wrap', v: r => `<span class="dim">${esc(short(r.summary || '', 140))}</span>${r.link ? ` <a href="${esc(r.link)}" target="_blank" rel="noopener">pdf</a>` : ''}` }];
def('MGMT', 'Management Changes', 'Company', { sec: true }, async (w, a, sec) => {
  const d = await http(`/api/mgmt?days=730&symbol=${enc(sec.symbol)}`);
  if (!d.items.length) return `<div class="dim">No management or board changes filed by ${esc(sec.symbol)} in the last two years.</div>`;
  const out = d.items.filter(r => r.action === 'OUT' && r.senior).length;
  return `<div style="padding:4px 8px">Two years: <b>${d.items.length}</b> changes, <b class="${out >= 2 ? 'dn' : ''}">${out}</b> senior exits (MD/CEO, CFO, COO, executive directors, auditors).</div>` + T(mgmtCols(false), d.items);
});
def('MGMTS', 'Management Changes Monitor', 'Market', {}, async (w, a) => {
  const tab = ['SENIOR', 'ALL', 'MINE', 'CHURN'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'SENIOR';
  const d = await http(`/api/mgmt?days=30&senior=${tab === 'SENIOR'}`);
  w.setTabs([['SENIOR', 'CEO / CFO / senior'], ['ALL', 'All changes'], ['MINE', 'My names'], ['CHURN', 'Repeated senior exits']].map(([c, l]) => ({ label: l, cmd: `MGMTS ${c}`, on: c === tab })));
  w.setRight('last 30 days, from exchange filings');
  w.refreshEvery(300);
  if (tab === 'CHURN') return d.churn.length ? T([{ h: 'Company', l: true, v: r => `<b>${esc(r[0])}</b>` }, { h: 'Senior exits, 30 days', v: r => `<b class="dn">${r[1]}</b>` }], d.churn, { cmd: r => `${r[0]} MGMT` }) : '<div class="dim">No company lost two or more senior people this month.</div>';
  const rows = tab === 'MINE' ? d.items.filter(r => r.mine) : d.items;
  return rows.length ? T(mgmtCols(true), rows, { cmd: r => (r.symbol ? `${r.symbol} MGMT` : ''), cls: r => (r.mine ? 'hl' : '') }) : '<div class="dim">Nothing in the last 30 days.</div>';
});
def('WHY', 'Why It Moved', 'Market', {}, async (w, a) => {
  const tab = ['ALL', 'MINE', 'UNEXPLAINED'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'ALL';
  const d = await http(`/api/why?mine=${tab === 'MINE'}&min_move=${tab === 'MINE' ? 0 : 3}`);
  w.setTabs([['ALL', 'Big movers (3%+)'], ['MINE', 'My names'], ['UNEXPLAINED', 'No filing or news']].map(([c, l]) => ({ label: l, cmd: `WHY ${c}`, on: c === tab })));
  w.setRight('today’s move with filings and news from the last two days');
  w.refreshEvery(120);
  let rows = d.items;
  if (tab === 'UNEXPLAINED') rows = rows.filter(r => !r.explained);
  if (!rows.length) return '<div class="dim">No stock has moved 3% or more yet.</div>';
  return T([{ h: 'Company', l: true, v: r => `<b>${esc(r.symbol)}</b> <span class="dim">${esc(short(r.industry || '', 18))}</span>` },
    { h: 'Last', v: r => N(r.last) }, { h: 'Day', v: r => P(r.chg, 2), cls: 'heat', style: r => heat(r.chg, 8) },
    { h: 'Sector', v: r => P(r.sector_chg, 1) }, { h: 'Vol x', v: r => (isNum(r.vol_ratio) ? N(r.vol_ratio, 1) : DASH) },
    { h: 'Likely reason', l: true, cls: 'wrap', v: r => (r.filings.map(f => `<span class="y">filing</span> ${esc(short(f.text, 150))}${f.link ? ` <a href="${esc(f.link)}" target="_blank" rel="noopener">pdf</a>` : ''}`)
      .concat(r.news.map(n => `<span class="dim">news</span> ${n.link ? `<a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(short(n.text, 150))}</a>` : esc(short(n.text, 150))}`)).join('<br>')) || '<span class="dim">nothing filed or in the news: check the sector or the market</span>' }],
  rows, { cmd: r => `${r.symbol} CN`, cls: r => (r.mine ? 'hl' : '') });
});

/* ================= ideas, pulse, tear sheet ================= */
def('IDEAS', 'Idea Generator', 'Market', {}, async (w, a) => {
  const tab = ['TOP', 'AVOID', 'MINE'].includes((a[0] || '').toUpperCase()) ? a[0].toUpperCase() : 'TOP';
  const d = await http('/api/ideas' + ((a[0] || '').toUpperCase() === 'REFRESH' ? '?refresh=true' : ''));
  w.setTabs([['TOP', 'Strongest signals'], ['AVOID', 'Warning signs'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `IDEAS ${c}`, on: c === tab })));
  w.setRight(`${N(d.companies, 0)} companies scored · refreshed ${new Date(d.computed * 1000).toLocaleTimeString('en-IN', { hour12: false })}`);
  const rows = tab === 'TOP' ? d.top : tab === 'AVOID' ? d.avoid : d.mine;
  if (!rows.length) return '<div class="dim">Nothing yet.</div>';
  return T([{ h: 'Score', v: r => `<b class="${r.score > 0 ? 'up' : 'dn'}">${r.score > 0 ? '+' : ''}${r.score}</b>` }, { h: 'Company', l: true, v: r => `<b>${esc(r.symbol)}</b> <span class="dim">${esc(short(r.name || '', 24))}</span>` },
    { h: 'Price', v: r => N(r.last) }, { h: '1M', v: r => P(r.r1m, 1) },
    { h: 'Why', l: true, cls: 'wrap', v: r => `${r.plus.map(x => `<span class="up">+</span> ${esc(x)}`).join('<br>')}${r.minus.length ? '<br>' + r.minus.map(x => `<span class="dn">−</span> ${esc(x)}`).join('<br>') : ''}` }],
  rows, { cmd: r => `${r.symbol} CHAT`, cls: r => (r.mine ? 'hl' : '') }) +
    '<div class="note" style="padding:4px 8px">Scored on the last 90 days: promoter and director buying, orders against revenue, results against their own trend, promoter and fund stake changes, guidance credibility and valuation band, less red flags, pledges and heavy dilution. A starting list for research, not a recommendation. Click a row to ask about the company. <span class="lnk" data-cmd="IDEAS REFRESH">Refresh now</span></div>';
});
def('PULSE', 'Pulse on My Names', 'Market', {}, async (w) => {
  const d = await http('/api/pulse');
  w.refreshEvery(60);
  w.setRight(`alerts sent today: ${d.fired_today || 0} · Telegram at ±4%, ±7%, ±10% and new 52-week highs or lows`);
  return T([{ h: 'Company', v: r => `<b>${esc(r.symbol)}</b>` }, { h: 'Last', v: r => N(r.last) }, { h: 'Day', v: r => P(r.chg, 2), cls: 'heat', style: r => heat(r.chg, 6) },
    { h: 'From 52W high', v: r => P(r.from_hi, 1) }, { h: 'From 52W low', v: r => P(r.from_lo, 1) },
    { h: '52W range', v: r => (isNum(r.lo52) ? `${N(r.lo52, 0)} – ${N(r.hi52, 0)}` : DASH) },
    { h: 'Alerts today', l: true, v: r => esc((r.fired || []).join(', ')) }], d.items, { cmd: r => `${r.symbol} GP` });
});
def('SNAP', 'Tear Sheet', 'Company', { sec: true }, async (w, a, sec) => {
  const url = `/snap/${enc(sec.symbol)}`;
  return `<div style="padding:8px"><h4>${esc(sec.symbol)} tear sheet</h4><div class="note">One printable page: price, results, shareholding, valuation band, guidance, orders, insider trades, red flags and latest filings. Open it, then Print → Save as PDF to keep or share it.</div>
    <div class="btns" style="margin:8px 0"><a class="fld" href="${url}" target="_blank" rel="noopener">Open the tear sheet</a> <a class="fld" href="${url}?ai=1" target="_blank" rel="noopener">Open with an AI summary</a></div>
    <iframe src="${url}" style="width:100%;height:70vh;border:1px solid #333;background:#fff"></iframe></div>`;
});

def('HELP', 'Function List', 'System', {}, async () => {
  const ex = { DES: 'RELIANCE DES', GP: 'RELIANCE GP 5Y  ·  NIFTY INDEX GP', FA: 'RELIANCE FA RAT', RV: 'HDFCBANK RV', CN: 'INFY CN', CACS: 'RELIANCE CACS',
    COMP: 'TCS COMP Nifty IT', HP: 'ITC HP 1Y', NOTE: 'SBIN NOTE', WEI: 'WEI 1M', MOST: 'MOST VOL', IMAP: 'IMAP', EQS: 'EQS WHERE pe<20 roe>18', MEMB: 'MEMB N50',
    CF: 'CF WATCH', FS: 'FS buyback  ·  FS sym:SBIN dividend', EVTS: 'EVTS RES', N: 'N WATCH  ·  N adani', W: 'W ADD LT', HELP: 'HELP', RES: 'RES MINE', RQ: 'TCS RQ', TG: 'TG', RF: 'RF ADD SBIN', TN: 'SBIN TN', CC: 'TCS CC', CALLS: 'CALLS FIND guidance', BRIEF: 'BRIEF', XL: 'XL', AI: 'AI', DCF: 'TCS DCF', TA: 'SBIN TA', SEAG: 'NIFTY INDEX SEAG', REL: 'SBIN REL HDFCBANK ICICIBANK 3Y',
    FLAG: 'KPL FLAG', FLAGS: 'FLAGS MINE', SHP: 'SBIN SHP', OWN: 'OWN DEALS', GUID: 'INOXINDIA GUID', GUIDE: 'GUIDE', MBU: 'SMLMAH MBU', MBUS: 'MBUS', PEER: 'PAGEIND PEER', SEASON: 'SEASON REACT', VBAND: 'SBIN VBAND', VBANDS: 'VBANDS', BRK: 'SBIN BRK ADD pat_yoy < 0', BRKS: 'BRKS', IDEAS: 'IDEAS', PULSE: 'PULSE', GROWTH: 'GROWTH', GROW: 'LT GROW', MGMTS: 'MGMTS', MGMT: 'INFY MGMT', WHY: 'WHY', GURU: 'GURU', VOLX: 'VOLX', RESDAY: 'RESDAY', SNAP: 'SBIN SNAP', CHAT: 'SBIN CHAT', PREP: 'INOXINDIA PREP', CCDIFF: 'INFY CCDIFF', INS: 'ADANIENT INS', INSIDER: 'INSIDER', ORD: 'BHEL ORD', ORDERS: 'ORDERS', FUND: 'AFFLE FUND', FUNDING: 'FUNDING PROMOTER', US: 'US',
    PORT: 'PORT ADD SBIN 100 850', XT: 'XT REDBOXINDIA', IPO: 'IPO  ·  IPO RHP', ALRT: 'ALRT SBIN > 1100', WS: 'WS SAVE MYDESK' };
  let h = '';
  ['Company', 'Market', 'System'].forEach(g => {
    const list = Object.values(FN).filter(f => f.group === g && !f.hidden);
    h += `<h4>${g} functions${g === 'Company' ? ' <small>run on the loaded security</small>' : ''}</h4>` + T([{ h: 'Code', v: r => esc(r.code) },
      { h: 'Function', l: true, v: r => esc(r.name) }, { h: 'Example', l: true, v: r => `<span class="y">${esc(ex[r.code] || r.code)}</span>` }], list, { cmd: r => r.code });
  });
  h += '<h4>Terminal commands</h4>' + T([{ h: 'Code', v: r => esc(r[0]) }, { h: 'Command', l: true, v: r => esc(r[1][0]) },
    { h: 'How', l: true, cls: 'wrap', v: r => `<span class="y">${esc(r[1][1])}</span>` }], Object.entries(GDESC), { cmd: r => (r[0] === 'DD' || r[0] === 'LAYOUT' ? 'WS' : null) });
  return h + `<div class="note">How it works: there is one command line, at the top. It drives the highlighted window (click a window or press Alt+1‥4).
    Type a company name or symbol and press Enter to load it and see every function available for it; the amber box shows the loaded security.
    Then type a function code (FA, GP 5Y, RV…) to run it on that security, or click a code in the strip under the window title.
    Type a number and Enter to pick a numbered item. Esc or “Menu” goes back; ↑↓ recalls commands; F11 or double-click a title bar maximises a window.</div>`;
});

/* ============================================================ VALUATION: DCF */
def('DCF', 'Discounted Cash Flow', 'Company', { sec: true }, async (w, a, sec) => {
  const e = enc(sec.symbol);
  const [fin, ov, snap] = await settle([http(`/api/financials/${e}`), http(`/api/overview/${e}`), http(`/api/snapshot?symbols=${e}`)]);
  if (!fin) throw new Error(`No financial statements available for ${sec.symbol}, so a DCF cannot be built.`);
  if (fin.lender) return '<div class="dim">A free-cash-flow DCF does not apply to banks and lenders: their debt is raw material, not financing. Use RV (P/B against ROE) for these.</div>';
  if (fin.currency !== 'INR') return `<div class="dim">${esc(sec.symbol)} reports to Yahoo in ${esc(fin.currency)}; this calculator works in rupees only for now.</div>`;
  const A = fin.annual, row = (list, label) => ((list.find(r => !r.head && r.label === label) || {}).values || []);
  const last = v => [...v].reverse().find(isNum);
  const fcf = row(A.cashflow, 'Free cash flow'), rev = row(A.income, 'Revenue'), np = row(A.income, 'Net profit'), cfo = row(A.cashflow, 'Cash from operations');
  const price = (snap && snap[sec.symbol] && snap[sec.symbol].last) || (ov && ov.currentPrice);
  const shares = (ov && isNum(ov.sharesOutstanding) ? ov.sharesOutstanding / 1e7 : last(row(A.balance, 'Shares outstanding (Cr)')));
  const nd = last(row(A.balance, 'Net debt'));
  const netDebt = isNum(nd) ? nd : (last(row(A.balance, 'Total debt')) || 0) - (last(row(A.balance, 'Cash and equivalents')) || 0);
  const recent = fcf.filter(isNum).slice(-3), avgFcf = recent.length ? recent.reduce((s, x) => s + x, 0) / recent.length : null;
  const revs = rev.filter(isNum), cagr = revs.length >= 2 && revs[0] > 0 ? (Math.pow(revs[revs.length - 1] / revs[0], 1 / (revs.length - 1)) - 1) * 100 : 10;
  const baseNote = avgFcf > 0 ? `average of the last ${recent.length} years’ free cash flow` : '60% of latest net profit, because recent free cash flow is negative';
  if (!w.st.DCF || w.st.DCF.sym !== sec.symbol) {
    const g1 = Math.round(Math.max(6, Math.min(25, cagr)));
    w.st.DCF = { sym: sec.symbol, base: Math.round(avgFcf > 0 ? avgFcf : (last(np) || 0) * 0.6), g1, g2: Math.max(6, Math.round(g1 / 2)), tg: 5, r: 12, netDebt: Math.round(netDebt), shares: +(+shares).toFixed(2) };
  }
  const st = w.st.DCF;
  w.setRight('Your assumptions · rupees crore · a calculator, not a recommendation');

  const value = (s, g1 = s.g1, r = s.r, tg = s.tg) => {
    if (r <= tg || !s.shares) return null;
    let f = s.base, pv = 0;
    const g2 = g1 === s.g1 ? s.g2 : Math.max(tg, g1 / 2);
    for (let y = 1; y <= 10; y++) { f *= 1 + (y <= 5 ? g1 : g2) / 100; pv += f / Math.pow(1 + r / 100, y); }
    const pvtv = f * (1 + tg / 100) / ((r - tg) / 100) / Math.pow(1 + r / 100, 10);
    return { pv, pvtv, ev: pv + pvtv, eq: pv + pvtv - s.netDebt, per: (pv + pvtv - s.netDebt) / s.shares };
  };
  const implied = s => {            // growth for years 1-5 that makes value equal today's price
    if (!isNum(price) || s.base <= 0) return null;
    let lo = -30, hi = 80;
    for (let i = 0; i < 60; i++) { const mid = (lo + hi) / 2, v = value(s, mid); if (!v) return null; if (v.per > price) hi = mid; else lo = mid; }
    return lo > 79 || lo < -29 ? null : (lo + hi) / 2;
  };
  const out = s => {
    const v = value(s);
    if (!v) return '<div class="err">The discount rate must be higher than terminal growth, and shares must be above zero.</div>';
    const up = isNum(price) ? (v.per / price - 1) * 100 : null, imp = implied(s);
    const rs = [-2, -1, 0, 1, 2].map(d => s.r + d), tgs = [-1, 0, 1].map(d => s.tg + d);
    const sens = `<table><thead><tr><th class="l">Discount rate ↓ · terminal growth →</th>${tgs.map(t => `<th>${N(t, 1)}%</th>`).join('')}</tr></thead><tbody>${
      rs.map(r => `<tr class="${r === s.r ? 'hl' : ''}"><td>${N(r, 1)}%</td>${tgs.map(t => { const x = value(s, s.g1, r, t); const u = x && isNum(price) ? (x.per / price - 1) * 100 : null;
        return `<td class="heat" style="${heat(u, 60)}">${x ? N(x.per, 0) : '—'}</td>`; }).join('')}</tr>`).join('')}</tbody></table>`;
    return `<div class="g2"><div><h4>Result</h4>${KV([
      ['PV of 10 years of cash flow', N(v.pv, 0)], ['PV of terminal value', `${N(v.pvtv, 0)} <span class="dim">(${N(v.pvtv / v.ev * 100, 0)}% of EV)</span>`],
      ['Enterprise value', N(v.ev, 0)], ['Less net debt', N(s.netDebt, 0)], ['Equity value', N(v.eq, 0)],
      ['Value per share', `<span class="y" style="font-size:1.3em">${N(v.per, 0)}</span>`], ['Current price', N(price)],
      ['Value vs price', P(up, 1)], ['Growth the price implies (yrs 1–5)', imp == null ? DASH : `<span class="y">${N(imp, 1)}%</span>`],
    ])}</div><div><h4>Value per share — sensitivity <small>shading: above or below today’s price</small></h4>${sens}</div></div>`;
  };
  const inp = (key, label, hint) => `<span>${label}</span><span><input class="in" data-f="${key}" value="${st[key]}" inputmode="decimal"> <span class="dim">${hint}</span></span>`;
  const hist = stmtTable(A.periods, [
    { label: 'Revenue', unit: 'cr', values: rev }, { label: 'Net profit', unit: 'cr', values: np },
    { label: 'Cash from operations', unit: 'cr', values: cfo }, { label: 'Free cash flow', unit: 'cr', values: fcf, bold: true }], { cagr: true });
  return win => {
    win.body.innerHTML = `<div class="g2"><div><h4>Assumptions <small>edit any box</small></h4><div class="kv inputs">
      ${inp('base', 'Starting free cash flow', 'Cr · ' + baseNote)}${inp('g1', 'Growth, years 1–5', '% a year · revenue CAGR was ' + N(cagr, 1) + '%')}
      ${inp('g2', 'Growth, years 6–10', '% a year')}${inp('tg', 'Terminal growth', '% · long-run nominal growth')}
      ${inp('r', 'Discount rate', '% · your required return')}${inp('netDebt', 'Net debt', 'Cr · negative means net cash')}${inp('shares', 'Shares', 'Cr')}
      </div></div><div><h4>What the company has actually done <small>${esc(fin.unit_label)}</small></h4>${hist}</div></div>
      <div class="out">${out(st)}</div>
      <div class="note">How to read it: “growth the price implies” is the honest question — is that growth believable for this business? The terminal value share shows how much of the answer rests on years beyond ten.
      Cash flows are Yahoo’s reported figures; check them against the annual report. This is arithmetic on your inputs, not investment advice.</div>`;
    win.body.addEventListener('input', ev => {
      const el = ev.target.closest('input[data-f]');
      if (!el) return;
      const v = parseFloat(el.value);
      if (isNum(v)) { st[el.dataset.f] = v; $('.out', win.body).innerHTML = out(st); }
    });
  };
});

/* ============================================================ TECHNICALS AND RISK */
const TA_ = {
  sma: (c, n) => (c.length >= n ? c.slice(-n).reduce((s, x) => s + x, 0) / n : null),
  emaSeries(c, n) { const k = 2 / (n + 1); let e = c[0]; return c.map(x => (e = x * k + e * (1 - k))); },
  rsi(c, n = 14) {
    if (c.length <= n) return null;
    let g = 0, l = 0;
    for (let i = 1; i <= n; i++) { const d = c[i] - c[i - 1]; if (d > 0) g += d; else l -= d; }
    g /= n; l /= n;
    for (let i = n + 1; i < c.length; i++) { const d = c[i] - c[i - 1]; g = (g * (n - 1) + Math.max(d, 0)) / n; l = (l * (n - 1) + Math.max(-d, 0)) / n; }
    return l === 0 ? 100 : 100 - 100 / (1 + g / l);
  },
  stdev(v) { const m = v.reduce((s, x) => s + x, 0) / v.length; return Math.sqrt(v.reduce((s, x) => s + (x - m) ** 2, 0) / (v.length - 1)); },
  maxDD(c) { let peak = c[0], dd = 0; c.forEach(x => { peak = Math.max(peak, x); dd = Math.min(dd, x / peak - 1); }); return dd * 100; },
  rets: c => c.slice(1).map((x, i) => x / c[i] - 1),
};
def('TA', 'Technicals & Risk', 'Company', { sec: true, index: true }, async (w, a, sec) => {
  const [d, nifty] = await settle([loadBars(sec, '3Y'), http(`/api/history?symbol=${enc('^NSEI')}&range=1Y`)]);
  if (!d || d.bars.length < 60) throw new Error(`Not enough price history for ${secLabel(sec)}.`);
  const b = d.bars, c = b.map(x => x.close), last = c[c.length - 1], prev = b[b.length - 2], lb = b[b.length - 1];
  w.setRight(`${d.src} · as of ${lb.time}`);
  const yr = b.slice(-250), yc = yr.map(x => x.close);
  const s20 = TA_.sma(c, 20), s50 = TA_.sma(c, 50), s100 = TA_.sma(c, 100), s200 = TA_.sma(c, 200);
  const e12 = TA_.emaSeries(c, 12), e26 = TA_.emaSeries(c, 26), macd = e12.map((x, i) => x - e26[i]), sig = TA_.emaSeries(macd, 9);
  const m = macd[macd.length - 1], sg = sig[sig.length - 1], rsi = TA_.rsi(c);
  const sd20 = TA_.stdev(c.slice(-20)), bbU = s20 + 2 * sd20, bbL = s20 - 2 * sd20;
  const tr = b.slice(-15).map((x, i, arr) => (i ? Math.max(x.high - x.low, Math.abs(x.high - arr[i - 1].close), Math.abs(x.low - arr[i - 1].close)) : null)).filter(isNum);
  const atr = tr.reduce((s, x) => s + x, 0) / tr.length;
  const hi52 = Math.max(...yr.map(x => x.high)), lo52 = Math.min(...yr.map(x => x.low));
  const vols = b.map(x => x.volume), v20 = TA_.sma(vols.slice(0, -1), 20);
  const r1 = TA_.rets(yc), vol = TA_.stdev(r1) * Math.sqrt(252) * 100, ret1y = (last / yc[0] - 1) * 100;
  let beta = null, corr = null;
  if (nifty && !(sec.type === 'index' && sec.y === '^NSEI')) {
    const nm = new Map(nifty.bars.map(x => [x.time, x.close])), pairs = [];
    for (let i = 1; i < yr.length; i++) if (nm.has(yr[i].time) && nm.has(yr[i - 1].time)) pairs.push([yr[i].close / yr[i - 1].close - 1, nm.get(yr[i].time) / nm.get(yr[i - 1].time) - 1]);
    if (pairs.length > 60) {
      const mx = pairs.reduce((s, p) => s + p[0], 0) / pairs.length, my = pairs.reduce((s, p) => s + p[1], 0) / pairs.length;
      const cov = pairs.reduce((s, p) => s + (p[0] - mx) * (p[1] - my), 0), vx = pairs.reduce((s, p) => s + (p[0] - mx) ** 2, 0), vy = pairs.reduce((s, p) => s + (p[1] - my) ** 2, 0);
      beta = cov / vy; corr = cov / Math.sqrt(vx * vy);
    }
  }
  const tag = (ok, yes, no) => `<span class="${ok ? 'up' : 'dn'}">${ok ? yes : no}</span>`;
  const vs = v => (isNum(v) ? `${N(v)} <span class="dim">·</span> ${P((last / v - 1) * 100, 1)}` : DASH);
  const piv = (prev.high + prev.low + prev.close) / 3;
  const rows = [
    ['Price vs 20-day average', vs(s20), isNum(s20) ? tag(last > s20, 'Above', 'Below') : DASH],
    ['Price vs 50-day average', vs(s50), isNum(s50) ? tag(last > s50, 'Above', 'Below') : DASH],
    ['Price vs 200-day average', vs(s200), isNum(s200) ? tag(last > s200, 'Above', 'Below') : DASH],
    ['50-day vs 200-day average', isNum(s200) ? P((s50 / s200 - 1) * 100, 1) : DASH, isNum(s200) ? tag(s50 > s200, '50 above 200 (golden-cross side)', '50 below 200 (death-cross side)') : DASH],
    ['RSI (14)', N(rsi, 1), rsi > 70 ? '<span class="dn">Overbought zone (&gt;70)</span>' : rsi < 30 ? '<span class="up">Oversold zone (&lt;30)</span>' : '<span class="dim">Neutral (30–70)</span>'],
    ['MACD (12, 26, 9)', `${N(m)} <span class="dim">signal</span> ${N(sg)}`, tag(m > sg, 'Above signal line', 'Below signal line')],
    ['Bollinger band (20, 2)', `${N(bbL, 0)} – ${N(bbU, 0)}`, last > bbU ? '<span class="dn">Above upper band</span>' : last < bbL ? '<span class="up">Below lower band</span>' : `<span class="dim">${N((last - bbL) / (bbU - bbL) * 100, 0)}% of the way up the band</span>`],
    ['Volume vs 20-day average', isNum(v20) && v20 ? X(lb.volume / v20) : DASH, isNum(v20) && v20 ? (lb.volume > 1.5 * v20 ? '<span class="y">Heavy</span>' : '<span class="dim">Normal</span>') : DASH],
  ];
  return `<div class="g2"><div><h4>Trend and momentum <small>${N(last)} on ${esc(String(lb.time))}</small></h4>${T([{ h: 'Measure', v: r => esc(r[0]) }, { h: 'Value', v: r => r[1] }, { h: 'Reading', l: true, v: r => r[2] }], rows)}
    <h4>Returns</h4>${T([['1W', 5], ['1M', 21], ['3M', 63], ['6M', 126], ['1Y', 250], ['2Y', 500]].map(([h, n]) => ({ h, v: () => (c.length > n ? P((last / c[c.length - 1 - n] - 1) * 100, 1) : DASH) })), [0])}</div>
    <div><h4>Levels</h4>${KV([['52-week high', `${N(hi52)} ${P((last / hi52 - 1) * 100, 1)}`], ['52-week low', `${N(lo52)} ${P((last / lo52 - 1) * 100, 1)}`],
      ['Pivot (previous session)', N(piv)], ['Resistance 1 / 2', `${N(2 * piv - prev.low)} / ${N(piv + prev.high - prev.low)}`],
      ['Support 1 / 2', `${N(2 * piv - prev.high)} / ${N(piv - prev.high + prev.low)}`], ['100-day average', vs(s100)]])}
    <h4>Risk <small>last 12 months</small></h4>${KV([['Volatility, annualised', N(vol, 1) + '%'], ['Average true range (14)', `${N(atr)} <span class="dim">(${N(atr / last * 100, 1)}% of price)</span>`],
      ['Max drawdown, 1 year', P(TA_.maxDD(yc), 1)], ['Max drawdown, 3 years', P(TA_.maxDD(c), 1)], ['Return / volatility, 1 year', N(ret1y / vol)],
      ['Beta vs Nifty', N(beta)], ['Correlation with Nifty', N(corr)]])}</div></div>
    <div class="note">Readings describe where the price is relative to its own history. They are not signals to buy or sell. Prices are adjusted for splits and bonuses.</div>`;
});

/* ============================================================ SEASONALITY */
def('SEAG', 'Seasonality', 'Company', { sec: true, index: true }, async (w, a, sec) => {
  const d = await loadBars(sec, 'MAX');
  w.setRight(`${d.src} · monthly price returns`);
  const ends = new Map();
  d.bars.forEach(b => ends.set(String(b.time).slice(0, 7), b.close));
  const keys = [...ends.keys()].sort(), ret = new Map();
  keys.forEach((k, i) => { if (i) ret.set(k, (ends.get(k) / ends.get(keys[i - 1]) - 1) * 100); });
  const years = [...new Set(keys.map(k => k.slice(0, 4)))].slice(-16).reverse();
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const cell = v => `<td class="heat" style="${heat(v, 12)}">${isNum(v) ? (v > 0 ? '+' : '') + N(v, 1) : ''}</td>`;
  const yearRet = y => { const ks = keys.filter(k => k.startsWith(y)), prev = keys[keys.indexOf(ks[0]) - 1]; return prev ? (ends.get(ks[ks.length - 1]) / ends.get(prev) - 1) * 100 : null; };
  const body = years.map(y => `<tr><td>${y}</td>${MON.map((_, m) => cell(ret.get(`${y}-${String(m + 1).padStart(2, '0')}`))).join('')}${cell(yearRet(y))}</tr>`).join('');
  const all = m => keys.filter(k => +k.slice(5) === m + 1 && ret.has(k)).map(k => ret.get(k));
  const stat = (label, fn, c = '') => `<tr class="sum"><td>${label}</td>${MON.map((_, m) => { const v = all(m); return v.length ? fn(v) : '<td></td>'; }).join('')}<td></td></tr>`;
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = `<table class="seag"><thead><tr><th class="l">%</th>${MON.map(m => `<th>${m}</th>`).join('')}<th>Year</th></tr></thead><tbody>${body}
      ${stat('Average, all years', v => cell(v.reduce((s, x) => s + x, 0) / v.length))}
      ${stat('Months up', v => `<td>${N(v.filter(x => x > 0).length / v.length * 100, 0)}%</td>`)}
      ${stat('Years counted', v => `<td class="dim">${v.length}</td>`)}</tbody></table>
      <div class="note" style="padding:0 8px 6px">Averages use every year of history available (${keys.length ? keys[0].slice(0, 4) : ''} onwards), not just the years shown. A pattern across few years is weak evidence.</div>`;
  };
});

/* ============================================================ RELATIVE PERFORMANCE */
const REL_COLORS = ['#f1f1f1', '#fb8b1e', '#4aa8ff', '#4af6c3', '#ff7ad9', '#ffd23f', '#b48cff'];
def('REL', 'Relative Performance', 'Company', { sec: true }, async (w, a, sec) => {
  if (!w.st.REL || w.st.REL.base !== sec.symbol) w.st.REL = { base: sec.symbol, others: [], range: '1Y', nifty: true };
  const st = w.st.REL;
  a.map(x => x.toUpperCase()).forEach(x => {
    if (['1M', '3M', '6M', 'YTD', '1Y', '3Y', '5Y', '10Y'].includes(x)) st.range = x;
    else if (x === 'CLEAR') st.others = [];
    else if (x === 'NIFTY') st.nifty = !st.nifty;
    else if (x !== sec.symbol && !st.others.includes(x) && st.others.length < 5) st.others.push(x);
  });
  w.cur.args = [...st.others, st.range];
  const list = [{ key: sec.symbol, label: sec.symbol }, ...st.others.map(s => ({ key: s, label: s })), ...(st.nifty ? [{ key: '^NSEI', label: 'NIFTY' }] : [])];
  const data = await settle(list.map(x => http(`/api/history?symbol=${enc(x.key)}&range=${st.range}`)));
  const ok = list.map((x, i) => ({ ...x, d: data[i], color: REL_COLORS[i % REL_COLORS.length] })).filter(x => x.d && x.d.bars.length > 1);
  if (!ok.length) throw new Error('No price history for these securities.');
  w.setRight('Rebased to 100 at the start of the period · Yahoo Finance');
  const bar = fields(['1M', '3M', '6M', 'YTD', '1Y', '3Y', '5Y', '10Y'].map(r => fld(r, `REL ${r}`, r === st.range)).join('') +
    `<label>Compare</label>${fld('NIFTY', 'REL NIFTY', st.nifty)}${fld('clear others', 'REL CLEAR', false)}<span class="sp"></span><span class="dim">add up to five: REL HDFCBANK ICICIBANK</span>`);
  const rows = ok.map(x => { const bs = x.d.bars, c = bs.map(z => z.close); return { ...x, ret: (c[c.length - 1] / c[0] - 1) * 100, dd: TA_.maxDD(c), vol: TA_.stdev(TA_.rets(c)) * Math.sqrt(252) * 100, last: c[c.length - 1] }; });
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = bar + '<div class="chart"></div>' + T([
      { h: 'Security', v: r => `<span style="color:${r.color}">━</span> ${esc(r.label)}` }, { h: 'Last', v: r => N(r.last) },
      { h: `Return ${st.range}`, v: r => P(r.ret, 1) }, { h: `vs ${esc(sec.symbol)}`, v: r => (r.key === sec.symbol ? DASH : P(r.ret - rows[0].ret, 1).replace('%', ' pts')) },
      { h: 'Max drawdown', v: r => P(r.dd, 1) }, { h: 'Volatility', v: r => N(r.vol, 1) + '%' }], rows, { sym: r => (r.key.startsWith('^') || r.key === sec.symbol ? null : r.key) });
    const box = $('.chart', win.body);
    if (!window.LightweightCharts) return noChart(box);
    const chart = baseChart(box, true);
    chart.applyOptions({ handleScroll: true, handleScale: true });
    rows.forEach((x, i) => {
      const base = x.d.bars[0].close;
      chart.addLineSeries({ color: x.color, lineWidth: i ? 1 : 2, priceLineVisible: false }).setData(x.d.bars.map(z => ({ time: z.time, value: +(z.close / base * 100).toFixed(2) })));
    });
    chart.timeScale().fitContent();
    win.cleanup = () => chart.remove();
  };
});

/* ============================================================ PORTFOLIO */
ACT.portdel = async (w, el) => { await http(`/api/portfolio/${enc(el.dataset.s)}`, { method: 'DELETE' }); w.go(null, 'PORT', [], false, true); };
def('PORT', 'Portfolio', 'Market', {}, async (w, a) => {
  const op = (a[0] || '').toUpperCase();
  let msg = '';
  if (op === 'ADD' || op === 'SET') {
    const sym = (a[1] || '').toUpperCase(), qty = parseFloat(a[2]), cost = parseFloat(a[3]);
    if (!sym || !isNum(qty) || !isNum(cost)) msg = 'Use: PORT ADD SYMBOL QUANTITY AVERAGE-COST — for example PORT ADD SBIN 100 850';
    else {
      try { await resolveSec(sym); await http(`/api/portfolio/${enc(sym)}`, jsonOpts('PUT', { qty, cost })); } catch (e) { msg = `Could not add ${sym}: ${e.message}`; }
    }
    w.cur.args = [];
  } else if (op === 'DEL' && a[1]) { await http(`/api/portfolio/${enc(a[1].toUpperCase())}`, { method: 'DELETE' }); w.cur.args = []; }
  const hold = await http('/api/portfolio');
  const help = '<div class="note">Add or change a holding: <span class="y">PORT ADD SBIN 100 850</span> (symbol, quantity, average cost). Remove: <span class="y">PORT DEL SBIN</span>. Holdings are stored only on this computer.</div>';
  if (!hold.length) return (msg ? `<div class="err">${esc(msg)}</div>` : '') + '<div class="dim">No holdings yet.</div>' + help;
  const [snap, u, cues] = await settle([http('/api/snapshot?symbols=' + hold.map(h => enc(h.symbol)).join(',')), uni(), http('/api/cues')]);
  const info = Object.fromEntries(((u && u.rows) || []).map(r => [r.symbol, r]));
  const rows = hold.map(h => {
    const q = (snap || {})[h.symbol] || {}, last = isNum(q.last) ? q.last : null;
    const value = last != null ? last * h.qty : null, invested = h.cost * h.qty;
    return { ...h, ...q, industry: (info[h.symbol] || {}).industry || 'Other', value, invested, pnl: value != null ? value - invested : null,
      pnlp: value != null && invested ? (value / invested - 1) * 100 : null, day: value != null && isNum(q.chg) ? value - value / (1 + q.chg / 100) : null };
  });
  const tot = k => rows.reduce((s, r) => s + (r[k] || 0), 0);
  const value = tot('value'), invested = tot('invested'), day = tot('day');
  rows.forEach(r => { r.weight = value ? (r.value || 0) / value * 100 : null; });
  const nifty = cues && cues.cues.find(c => c.label === 'NIFTY');
  const dayPct = value - day ? day / (value - day) * 100 : null;
  const sectors = {};
  rows.forEach(r => { sectors[r.industry] = (sectors[r.industry] || 0) + (r.value || 0); });
  const top = [...rows].sort((x, y) => (y.weight || 0) - (x.weight || 0));
  w.setRight('Yahoo (delayed) · stored on this computer');
  w.refreshEvery(60);
  const money = v => (isNum(v) ? N(v, 0) : DASH), signed = v => (isNum(v) ? `<span class="${cls(v)}">${v > 0 ? '+' : ''}${N(v, 0)}</span>` : DASH);
  return (msg ? `<div class="err">${esc(msg)}</div>` : '') + `<div class="g3"><div><h4>Summary <small>₹</small></h4>${KV([
    ['Current value', `<span class="y">${money(value)}</span>`], ['Invested', money(invested)], ['Total gain / loss', `${signed(value - invested)} ${P(invested ? (value / invested - 1) * 100 : null, 1)}`],
    ['Today', `${signed(day)} ${P(dayPct)}`], ['Nifty today', nifty ? P(nifty.chg) : DASH], ['Today vs Nifty', nifty && isNum(dayPct) ? P(dayPct - nifty.chg).replace('%', ' pts') : DASH]])}</div>
    <div><h4>Concentration</h4>${KV([['Holdings', rows.length], ['Largest position', top[0] ? `${esc(top[0].symbol)} ${N(top[0].weight, 1)}%` : DASH],
      ['Top 3 weight', N(top.slice(0, 3).reduce((s, r) => s + (r.weight || 0), 0), 1) + '%'], ['Sectors', Object.keys(sectors).length]])}</div>
    <div><h4>Sector mix</h4>${T([{ h: 'Sector', v: r => esc(short(r[0], 26)) }, { h: 'Weight', v: r => N(value ? r[1] / value * 100 : 0, 1) + '%', cls: 'heat', style: r => heat(value ? r[1] / value * 100 : 0, 60) }],
      Object.entries(sectors).sort((x, y) => y[1] - x[1]))}</div></div><h4>Holdings</h4>` +
    T([{ h: 'Symbol', k: 'symbol', v: r => esc(r.symbol) }, { h: 'Qty', k: 'qty', v: r => N(r.qty, 0) }, { h: 'Avg cost', k: 'cost', v: r => N(r.cost) },
      { h: 'Last', k: 'last', v: r => N(r.last) }, { h: 'Day', k: 'chg', v: r => P(r.chg), cls: 'heat', style: r => heat(r.chg, 5) }, { h: 'Value', k: 'value', v: r => money(r.value) },
      { h: 'Gain / loss', k: 'pnl', v: r => signed(r.pnl) }, { h: 'Gain %', k: 'pnlp', v: r => P(r.pnlp, 1) }, { h: 'Weight', k: 'weight', v: r => (isNum(r.weight) ? N(r.weight, 1) + '%' : DASH) },
      { h: '1M', k: 'r1m', v: r => P(r.r1m, 1) }, { h: '1Y', k: 'r1y', v: r => P(r.r1y, 1) }, { h: 'Fr 52wH', k: 'from_hi', v: r => P(r.from_hi, 1) },
      { h: '', v: r => `<button class="x" data-act="portdel" data-s="${esc(r.symbol)}" title="Remove">×</button>` }],
    sortRows(rows, w.sort, 'weight'), { sort: w.sort, sym: r => r.symbol }) + help;
});

/* ============================================================ PRICE ALERTS */
ACT.alrtdel = async (w, el) => { await http(`/api/alerts/${el.dataset.id}`, { method: 'DELETE' }); w.go(null, 'ALRT', [], false, true); };
def('ALRT', 'Price Alerts', 'Market', {}, async (w, a) => {
  let msg = '';
  if (a.length) {
    const m = /^([A-Z0-9&-]+)?\s*(>|<|ABOVE|BELOW)\s*([\d.]+)$/.exec(a.join(' ').toUpperCase().trim());
    const sym = m && (m[1] || (w.sec && w.sec.type === 'eq' && w.sec.symbol));
    if (!m || !sym) msg = 'Use: ALRT SBIN > 1100  or  ALRT SBIN < 950';
    else {
      try {
        await resolveSec(sym);
        await http('/api/alerts', jsonOpts('POST', { symbol: sym, op: m[2] === 'ABOVE' ? '>' : m[2] === 'BELOW' ? '<' : m[2], level: parseFloat(m[3]) }));
        if (window.Notification && Notification.permission === 'default') Notification.requestPermission();
      } catch (e) { msg = `Could not set the alert: ${e.message}`; }
    }
    w.cur.args = [];
  }
  const alerts = await http('/api/alerts');
  const syms = [...new Set(alerts.map(x => x.symbol))];
  const snap = syms.length ? await http('/api/snapshot?symbols=' + syms.map(enc).join(',')).catch(() => ({})) : {};
  w.setRight('Checked every minute against delayed prices, while the terminal is running');
  w.refreshEvery(30);
  const help = '<div class="note">Set one: <span class="y">ALRT SBIN > 1100</span> or <span class="y">ALRT SBIN < 950</span>. When it triggers, the bottom bar flashes and, if you allow it, your browser shows a notification. Prices are delayed by several minutes, so treat alerts as a nudge, not a trading trigger.</div>';
  if (!alerts.length) return (msg ? `<div class="err">${esc(msg)}</div>` : '') + '<div class="dim">No alerts set.</div>' + help;
  const when = ts => new Date(ts * 1000).toLocaleString('en-IN', { hour12: false, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  return (msg ? `<div class="err">${esc(msg)}</div>` : '') + T([
    { h: 'Symbol', v: r => esc(r.symbol) }, { h: 'Alert when', l: true, v: r => `${r.op === '>' ? 'rises above' : 'falls below'} <span class="y">${N(r.level)}</span>` },
    { h: 'Last', v: r => N((snap[r.symbol] || {}).last) },
    { h: 'Distance', v: r => { const l = (snap[r.symbol] || {}).last; return isNum(l) ? P((r.level / l - 1) * 100, 1) : DASH; } },
    { h: 'Status', l: true, v: r => (r.hit_ts ? `<span class="up">Triggered ${esc(when(r.hit_ts))} at ${N(r.hit_px)}</span>` : '<span class="dim">Watching</span>') },
    { h: 'Set', l: true, v: r => `<span class="dim">${esc(when(r.created))}</span>` },
    { h: '', v: r => `<button class="x" data-act="alrtdel" data-id="${r.id}" title="Delete">×</button>` }],
  alerts, { sym: r => r.symbol, cls: r => (r.hit_ts ? 'hl' : '') }) + help;
});

/* ============================================================ WORKSPACES */
def('WS', 'Workspaces & Layout', 'System', {}, async () => {
  const saved = wsNames().filter(n => !n.startsWith('~'));
  const rows = [['MORNING', 'Built in', 'Indices · filings · watchlist · news'], ['SCREENING', 'Built in', 'Screener · sector map · movers · watchlist'],
    ...saved.map(n => [n, 'Saved', (store.get('ws:' + n, { cols: [] }).cols || []).flatMap(c => c.items.map(i => (i.sec && FN[i.fn] && FN[i.fn].sec ? secKey(i.sec) + ' ' : '') + i.fn)).join(' · ')])];
  return `<h4>Workspaces <small>click one to switch to it</small></h4>` + T([{ h: 'Name', v: r => esc(r[0]) }, { h: 'Type', l: true, v: r => `<span class="dim">${r[1]}</span>` },
    { h: 'Windows', l: true, cls: 'wrap', v: r => esc(r[2]) }, { h: '', v: r => (r[1] === 'Saved' ? `<button class="x" data-cmd="WS DEL ${esc(r[0])}" title="Delete">×</button>` : '') }],
  rows, { cmd: r => `WS LOAD ${r[0]}` }) +
  `<h4>Commands</h4>` + T([{ h: 'Type', v: r => `<span class="y">${esc(r[0])}</span>` }, { h: 'What it does', l: true, cls: 'wrap', v: r => esc(r[1]) }], [
    ['WS SAVE MYDESK', 'Save the current arrangement — windows, sizes, and what each one shows — under a name'],
    ['WS LOAD MYDESK', 'Switch to a saved workspace (WS BACK returns to where you were)'],
    ['DD SBIN', 'Deep dive: one company laid out across six windows'],
    ['LAYOUT 2X2', 'Rearrange into a shape: 1, 2, 3, 2X2, 1+2, 1+3, 3X2, 4X2; LAYOUT EQUAL evens out sizes'],
    ['WIN NEW / WIN CLOSE', 'Add a window (up to 12) or close the highlighted one'],
    ['FONT 14', 'Text size; FONT + and FONT - step it']]) +
  `<div class="note">With the mouse: drag any border between windows to resize; double-click a border to split evenly. Drag a window’s title bar onto another window to move it — drop on the left or right edge to make a new column, on the top or bottom half to stack. Every window has CSV, minimise, maximise and close buttons. Your arrangement is remembered automatically.</div>`;
});

/* ============================================================ IPO PIPELINE AND DRHP ANALYSIS */
def('IPO', 'IPO Pipeline & DRHP Analysis', 'Market', {}, async (w, a) => {
  const KINDS = [['DRHP', 'Draft documents (DRHP)'], ['RHP', 'Red herring (RHP)'], ['FINAL', 'Final prospectus']];
  const first = (a[0] || '').toUpperCase();
  if (first === 'DOC' && a[1]) {
    const d = await http(`/api/drhp/${enc(a[1])}`);
    const doc = d.doc, an = d.analysis || {};
    w.setTabs(KINDS.map(([c, l]) => ({ label: l, cmd: `IPO ${c}`, on: c === doc.kind })));
    w.setRight('Source: SEBI · extracted by pattern matching — verify in the document');
    let h = `<div class="name">${esc(doc.company.toUpperCase())}</div>
      <div class="dim">${esc(doc.doc_type)} · on SEBI’s site ${esc(doc.date)}${an.pages ? ` · ${N(an.pages, 0)} pages · ${N(an.size_mb, 1)} MB` : ''}</div>
      <div class="links">${an.pdf ? `<a href="${esc(an.pdf)}" target="_blank" rel="noopener">Open the full PDF</a>` : ''}
        <a href="${esc(doc.url)}" target="_blank" rel="noopener">SEBI page</a><span class="lnk" data-cmd="AI SRC drhp:${esc(doc.id)}">Ask AI about this document</span><span class="lnk" data-k data-cmd="IPO ${esc(doc.kind)}">Back to the list</span></div>`;
    if (an.error) return h + `<div class="err">Could not read this document: ${esc(an.error)}</div>`;
    if (!an.text_found) h += '<div class="note"><span class="y">This PDF appears to be scanned images, so no text could be extracted.</span> Open the PDF to read it.</div>';
    const facts = Object.entries(an.facts || {});
    h += `<div class="g2"><div><h4>Key facts <small>from the cover page</small></h4>${facts.length
      ? `<div class="kv facts">${facts.map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v)}</span>`).join('')}</div>` : '<div class="dim">Nothing could be read from the cover page.</div>'}</div>
      <div><h4>Top risk factors <small>in the company’s own order</small></h4>${(an.risks || []).length
      ? '<ol class="risks">' + an.risks.map(r => `<li>${esc(r)}</li>`).join('') + '</ol>' : '<div class="dim">The risk-factor headings could not be picked out.</div>'}</div></div>`;
    Object.entries(an.sections || {}).forEach(([label, s]) => {
      h += `<h4>${esc(label)} <small>PDF page ${s.page}${an.pdf ? ` · <a href="${esc(an.pdf)}#page=${s.page}" target="_blank" rel="noopener">open at this page</a>` : ''}</small></h4><div class="doc">${esc(s.text)}</div>`;
    });
    if (!Object.keys(an.sections || {}).length && an.text_found) h += '<div class="note">This document has no standard contents page (common for addenda and notices), so sections could not be located.</div>';
    h += '<h4>News on the company <small>last 30 days</small></h4>' + (d.news && d.news.length ? newsRows(d.news, 15) : '<div class="dim">No recent headlines found.</div>');
    return h + '<div class="note">This is a first read to get you to the right pages, not an assessment. Text comes straight from the PDF, so tables lose their layout — use “open at this page” for the numbers.</div>';
  }
  const st = w.st.IPO = w.st.IPO || { kind: 'DRHP', q: '' };
  if (first === 'FIND') st.q = a.slice(1).join(' ').trim();
  else if (first === 'CLEAR') st.q = '';
  else if (KINDS.some(k => k[0] === first) || first === 'ALL') { st.kind = first; st.q = ''; }
  w.cur.args = st.q ? ['FIND', ...st.q.split(' ')] : [st.kind];
  const d = await http(st.q ? `/api/drhp?q=${enc(st.q)}&limit=300` : `/api/drhp?kind=${st.kind}&limit=300`);
  w.setTabs([...KINDS, ['ALL', 'All documents']].map(([c, l]) => ({ label: l, cmd: `IPO ${c}`, on: !st.q && c === st.kind })));
  const cov = d.coverage || {};
  const hist = Object.values(cov.history || {}).every(h => h.done) ? `history complete to ${cov.oldest}` : `loading history, back to ${cov.oldest || '…'}`;
  const checked = d.last_poll ? new Date(d.last_poll * 1000).toLocaleTimeString('en-IN', { hour12: false }) : '—';
  w.setRight(`SEBI · new drafts checked every 30 s · last ${checked} · ${N(cov.total, 0)} documents, ${N(cov.read, 0)} read · ${hist}${d.analysing ? ' · reading one now…' : ''}${d.last_error ? ' · SEBI ERROR: ' + d.last_error : ''}`);
  w.refreshEvery(st.q ? 0 : 20);
  const box = fields(`<label>Search</label><input class="in wide" data-run="IPO FIND" value="${esc(st.q)}" placeholder="company, promoter, banker, sector, risk… e.g. Kotak · solar · “offer for sale” · Coal India" autocomplete="off">${
    st.q ? fld('clear', 'IPO CLEAR', false) : ''}<span class="sp"></span><span class="dim">Enter to search</span>`);
  const kindName = { DRHP: 'Draft', RHP: 'RHP', FINAL: 'Prospectus' };
  const fresh = r => !r.backlog && Date.now() / 1000 - r.first_seen < 3 * 86400;
  if (!d.items.length) {
    const why = st.q ? `Nothing matches “${esc(st.q)}”. Names match across every document; contents match only in documents already read (${N(cov.read, 0)} of ${N(cov.total, 0)}) — open one to read it now.`
      : 'Nothing loaded from SEBI yet — the first check happens within 30 seconds of starting.';
    return win => { win.body.className = 'body flush'; win.body.innerHTML = box + `<div class="dim" style="padding:6px 8px">${why}</div>`; };
  }
  const cols = [
    { h: 'On SEBI', v: r => `<span class="w">${esc(r.date)}</span>` },
    ...(st.q || st.kind === 'ALL' ? [{ h: 'List', l: true, v: r => `<span class="dim">${kindName[r.kind] || r.kind}</span>` }] : []),
    { h: 'Company', l: true, v: r => `<span class="lnk">${markTerms(esc(r.company), d.terms)}</span>` },
    { h: 'Document', l: true, v: r => `<span class="y">${esc(r.doc_type)}</span>` },
    ...(st.q ? [{ h: 'Where it matched', l: true, cls: 'wrap', v: r => (r.where ? `<span class="dim">${esc(r.where)}:</span> ${markTerms(esc(r.snippet), d.terms)}` : '<span class="dim">company name</span>') }]
      : [{ h: 'Status', l: true, v: r => (fresh(r) ? `<span class="up">NEW · seen ${esc(new Date(r.first_seen * 1000).toLocaleString('en-IN', { hour12: false, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }))}</span>` : '') +
        (r.analysed ? ' <span class="dim">read</span>' : '') }]),
  ];
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = box + (st.q ? `<div class="dim" style="padding:3px 8px">${N(d.items.length, 0)} documents match${d.items.length >= 300 ? ' (showing the newest 300)' : ''}</div>` : '') +
      T(cols, d.items, { cmd: r => `IPO DOC ${r.id}`, cls: r => (fresh(r) ? 'hl' : '') }) +
      `<div class="note" style="padding:0 8px 6px">Click a document for a first read: issue structure, bankers, objects, financial summary, pricing basis, litigation and top risk factors. Search matches company names in every document, and the contents of documents already read — the terminal reads main documents from the last ${180 / 30} months in the background (one every two minutes); older ones are read when you open them.</div>`;
  };
});


/* ============================================================ X TIMELINE (X's own embed) */
let _xWidgets = null;
function loadXWidgets() {
  if (window.twttr && window.twttr.widgets) return Promise.resolve(window.twttr);
  if (!_xWidgets) {
    _xWidgets = new Promise((resolve, reject) => {
      const sc = document.createElement('script');
      sc.src = 'https://platform.twitter.com/widgets.js';
      sc.async = true;
      sc.onload = () => (window.twttr && window.twttr.ready ? window.twttr.ready(resolve) : resolve(window.twttr));
      sc.onerror = () => { _xWidgets = null; reject(new Error('X’s widget script could not load')); };
      document.head.appendChild(sc);
    });
  }
  return _xWidgets;
}
ACT.xpop = (w, el) => {
  const W = 470, H = Math.max(600, screen.availHeight - 40);
  const left = Math.max(0, screen.availLeft + screen.availWidth - W), top = screen.availTop || 0;
  const pop = window.open(`https://x.com/${el.dataset.h}`, `x_${el.dataset.h}`, `popup=yes,width=${W},height=${H},left=${left},top=${top}`);
  if (pop) pop.focus(); else w.setRight('Your browser blocked the side window — allow pop-ups for localhost:8787 and click again');
};
def('XT', 'X Timeline', 'Market', {}, async (w, a) => {
  const saved = store.get('xtHandles', ['REDBOXINDIA', 'DeItaone']);
  const handle = ((a[0] || w.st.XT || saved[0] || 'REDBOXINDIA') + '').replace(/^@/, '').replace(/[^A-Za-z0-9_]/g, '').slice(0, 15);
  w.st.XT = handle;
  w.cur.args = [handle];
  if (!saved.includes(handle)) store.set('xtHandles', [handle, ...saved].slice(0, 12));
  const list = store.get('xtHandles', saved);
  w.setRight(`X’s official embedded timeline · @${handle} · shown by X, not stored by the terminal`);
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = fields(`<label>Account</label>${list.map(h => fld('@' + h, `XT ${h}`, h === handle)).join('')}
      <input class="in" data-run="XT" placeholder="@handle" autocomplete="off" style="width:130px"><span class="sp"></span>
      <button class="fld on" data-act="xpop" data-h="${esc(handle)}">Open @${esc(handle)} in a side window</button>`) +
      `<div class="xt"><a class="twitter-timeline" data-theme="dark" data-dnt="true" data-chrome="noheader nofooter noborders transparent"
        href="https://twitter.com/${esc(handle)}">Loading @${esc(handle)} from X…</a></div>
      <div class="note xtnote" style="padding:4px 8px">This is X’s own embedded timeline, the widget news sites use; it is free and needs no API key. X shows it only to browsers signed in to X — if it stays blank or asks you to sign in, sign in at x.com in this browser and reload. Posts here are not added to the news wire or alerts.</div>`;
    // If X sends back an empty widget, the browser is not signed in to X: say so plainly.
    setTimeout(() => {
      const f = win.body.querySelector('.xt iframe');
      if (win.cur && win.cur.fn === 'XT' && (!f || f.getBoundingClientRect().height < 40)) {
        const box = win.body.querySelector('.xt');
        if (box) box.insertAdjacentHTML('afterbegin', `<div class="xtsign"><b>X is not showing @${esc(handle)}’s feed inside the terminal.</b><br>
          Your browser blocks X’s sign-in inside embedded frames (third-party cookies), so signing in again will not help.
          <br><button class="fld on" data-act="xpop" data-h="${esc(handle)}" style="margin:6px 0">Open @${esc(handle)} in a side window</button>
          <br><span class="dim">That opens X’s own page for @${esc(handle)} in a small window beside the terminal — there your sign-in works and new posts load live.</span></div>`);
      }
    }, 9000);
    loadXWidgets().then(t => t.widgets.load(win.body)).catch(err => {
      const n = win.body.querySelector('.xtnote');
      if (n) n.innerHTML = `<span class="dn">${esc(err.message)}.</span> ` + n.innerHTML;
    });
  };
});

/* ============================================================ RESULTS COCKPIT (exchange XBRL) */
const crN = v => (isNum(v) ? N(v, Math.abs(v) < 100 ? 1 : 0) : DASH);
const bps = v => (isNum(v) ? `<span class="${cls(v)}">${v > 0 ? '+' : ''}${N(v, 0)} bp</span>` : DASH);
def('RES', 'Results Cockpit', 'Market', {}, async (w, a) => {
  const tab = (a[0] || 'ALL').toUpperCase() === 'MINE' ? 'MINE' : 'ALL';
  const [d, wl, fun] = await Promise.all([http('/api/results/latest?hours=48'), http('/api/watchlist'), http('/api/funnel').catch(() => ({ rows: [] }))]);
  const mine = new Set([...wl, ...fun.rows.filter(r => r.stage !== 'DROP').map(r => r.symbol)]);
  w.setTabs([['ALL', 'All results, last 48 h'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `RES ${c}`, on: c === tab })));
  w.setRight(`Straight from the XBRL filed with NSE · checked every 20 s · last ${d.last_poll ? new Date(d.last_poll * 1000).toLocaleTimeString('en-IN', { hour12: false }) : '—'}${d.last_error ? ' · ERROR ' + d.last_error : ''}`);
  w.refreshEvery(20);
  const pend = (d.pending || []).filter(r => tab === 'ALL' || mine.has(r.symbol));
  const pendHtml = pend.length ? `<h4 style="margin:0">Filed, figures pending <small>results announced on NSE or BSE; numbers appear below once the structured data is filed</small></h4>` + T([
    { h: 'Filed', v: r => `<span class="y">${esc(r.published.slice(5, 16))}</span>` },
    { h: 'Company', v: r => (r.symbol ? `${esc(r.symbol)} <span class="dim">${esc(short(r.company, 22))}</span>` : `<span class="dim">${esc(short(r.company, 30))}</span>`) },
    { h: 'Source', l: true, v: r => esc(r.source) },
    { h: 'Filing', l: true, cls: 'wrap', v: r => `${esc(r.summary.replace(/^BSE \d+ \| /, '').replace(/^.*?has informed the Exchange (about|regarding)\s*/i, '').replace(/\s*\|\s*/g, ' - ').slice(0, 160))} ${
      r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">PDF</a> · <span class="lnk" data-cmd="AI SRC ${esc(r.link)}">ask AI</span>` : ''}` }],
  pend, { sym: r => r.symbol, cls: r => (mine.has(r.symbol) ? 'hl' : '') }) : '';
  let rows = d.items.filter(r => tab === 'ALL' || mine.has(r.symbol));
  rows = sortRows(rows.map(r => ({ ...r, when: r.seen })), w.sort, 'when');
  if (!rows.length && !pend.length) return `<div class="dim">${tab === 'MINE' ? 'None of your watchlist or funnel names has filed results in the last 48 hours.' : 'No results recorded in the last 48 hours yet — the list fills as companies file.'}</div>`;
  const t = ts => new Date(ts * 1000).toLocaleString('en-IN', { hour12: false, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = pendHtml + (pend.length ? '<h4 style="margin:6px 0 0">Figures</h4>' : '') + T([
      { h: 'Filed', k: 'when', v: r => `<span class="dim">${esc(t(r.seen))}</span>` },
      { h: 'Company', k: 'symbol', v: r => `${esc(r.symbol)} <span class="dim">${esc(short(r.company, 22))}</span>` },
      { h: 'Qtr', v: r => `<span class="dim">${esc(r.qe.slice(2, 7))}${r.basis === 'Standalone' ? ' S' : ''}</span>` },
      { h: 'Revenue', k: 'revenue', v: r => crN(r.bank ? r.nii : r.revenue) + (r.bank ? ' <span class="dim">NII</span>' : '') },
      { h: 'YoY', k: 'revenue_yoy', v: r => P(r.bank ? r.nii_yoy : r.revenue_yoy, 1), cls: 'heat', style: r => heat(r.bank ? r.nii_yoy : r.revenue_yoy, 40) },
      { h: 'EBITDA m', k: 'ebitda_m', v: r => (isNum(r.ebitda_m) ? N(r.ebitda_m, 1) + '%' : DASH) },
      { h: 'Δ YoY', k: 'ebitda_m_yoy_bps', v: r => bps(r.ebitda_m_yoy_bps) },
      { h: 'PAT', k: 'pat', v: r => crN(r.pat) },
      { h: 'PAT YoY', k: 'pat_yoy', v: r => P(r.pat_yoy, 1), cls: 'heat', style: r => heat(r.pat_yoy, 60) },
      { h: 'EPS', k: 'eps', v: r => N(r.eps) },
    ], rows, { sort: w.sort, cmd: r => `${r.symbol} RQ`, cls: r => (mine.has(r.symbol) ? 'hl' : '') }) +
      '<div class="note" style="padding:0 8px 6px">₹ crore. Consolidated where filed (S = standalone only). EBITDA = profit before tax and exceptional items + finance costs + depreciation − other income. Highlighted rows are your watchlist and funnel names. Click a row for the company’s official quarterly history.</div>';
  };
});

def('RSUM', 'Results Summaries', 'Market', {}, async (w, a) => {
  const tab = (a[0] || 'ALL').toUpperCase() === 'MINE' ? 'MINE' : 'ALL';
  const [d, wl, fun] = await Promise.all([http('/api/results/summaries'), http('/api/watchlist'), http('/api/funnel').catch(() => ({ rows: [] }))]);
  const mine = new Set([...wl, ...fun.rows.filter(r => r.stage !== 'DROP').map(r => r.symbol)]);
  w.setTabs([['ALL', 'All companies'], ['MINE', 'My names']].map(([c, l]) => ({ label: l, cmd: `RSUM ${c}`, on: c === tab })));
  const st = d.status || {};
  w.setRight(`${st.current ? 'reading ' + esc(st.current) + ' · ' : ''}${d.queued ? d.queued + ' in line · ' : ''}${st.last_error ? 'ERROR ' + esc(st.last_error) : 'local model'}`);
  w.refreshEvery(10);
  const items = d.items.filter(r => tab === 'ALL' || mine.has(r.symbol));
  if (!items.length) return `<div class="dim">${tab === 'MINE' ? 'None of your names has filed results in the last 36 hours.' : 'No results filed in the last 36 hours yet. Each one appears here the moment it is filed.'}</div>`;
  const cr = x => (isNum(x) ? x.toLocaleString('en-IN', { maximumFractionDigits: Math.abs(x) < 100 ? 1 : 0 }) : DASH);
  const bp = x => (isNum(x) ? `<span class="${x >= 0 ? 'up' : 'dn'}">${x > 0 ? '+' : ''}${Math.round(x)}bp</span>` : DASH);
  const table = (f, xbrl) => {
    const bank = xbrl && f.bank;
    const lines = bank
      ? [['NII', 'nii'], ['PAT', 'pat'], ['EPS', 'eps']]
      : [['Revenue', 'revenue'], ['EBITDA', 'ebitda'], ['PAT', 'pat'], ['EPS', 'eps']];
    let h = `<table class="rs"><tr><th></th><th>₹ cr</th><th>YoY</th><th>${f.months === 6 ? 'HoH' : 'QoQ'}</th></tr>`;
    lines.forEach(([l, k]) => { if (isNum(f[k]) || isNum(f[k + '_yoy'])) h += `<tr><td>${l}</td><td>${k === 'eps' ? N(f[k]) : cr(f[k])}</td><td>${P(f[k + '_yoy'], 1)}</td><td>${P(f[k + '_qoq'], 1)}</td></tr>`; });
    if (!bank && isNum(f.ebitda_m)) h += `<tr><td>EBITDA m</td><td>${N(f.ebitda_m, 1)}%</td><td>${bp(xbrl ? f.ebitda_m_yoy_bps : f.ebitda_m_yoy_bps)}</td><td>${bp(f.ebitda_m_qoq_bps)}</td></tr>`;
    if (isNum(f.exceptional) && Math.abs(f.exceptional) > 0.005) h += `<tr><td>Exceptional</td><td>${cr(f.exceptional)}</td><td></td><td></td></tr>`;
    return h + '</table>';
  };
  const card = r => {
    const x = r.xbrl, f = r.data;
    const when = r.published.slice(11, 16), day = r.published.slice(5, 10);
    const v = r.verdict, p = r.px;
    const vcls = v ? (v.score >= 1 ? 'vup' : v.score <= -1 ? 'vdn' : 'vfl') : '';
    const badge = v ? `<span class="vb ${vcls}" title="${esc((v.why || []).join('; ') + (v.against ? ' — judged against ' + v.against : ''))}">${esc(v.label)}</span>` : '';
    const move = p && isNum(p.last) ? `<span class="rpx">${N(p.last, p.last < 100 ? 2 : 1)}${isNum(p.day) ? ` <span class="${p.day >= 0 ? 'up' : 'dn'}">${p.day > 0 ? '+' : ''}${p.day.toFixed(1)}%</span> day` : ''}${
      p.traded && isNum(p.since) ? ` · <b class="${p.since >= 0 ? 'up' : 'dn'}">${p.since > 0 ? '+' : ''}${p.since.toFixed(1)}%</b> since filing${isNum(p.high_since) ? ` <span class="dim">(peak ${p.high_since > 0 ? '+' : ''}${p.high_since.toFixed(1)}%)</span>` : ''}` : ' · <span class="dim">not traded since filing</span>'}</span>` : '';
    const head = `<div class="rsh${mine.has(r.symbol) ? ' hl' : ''}">${badge}${r.symbol ? `<span class="lnk" data-cmd="${esc(r.symbol)} RQ">${esc(r.symbol)}</span>` : ''} <span class="dim">${esc(short(r.company, 34))}</span>
      <span class="rst">${esc(r.source)} ${day} ${when}${r.link ? ` · <a href="${esc(r.link)}" target="_blank" rel="noopener">PDF</a> · <span class="lnk" data-cmd="AI SRC ${esc(r.link)}">ask AI</span>` : ''}</span></div>`;
    let body = move ? `<div class="rsm">${move}</div>` : '';
    if (v && v.why && v.why.length) body += `<div class="rsm">${esc(v.why.join('; '))}</div>`;
    if (x) body += `<div class="rsm">${esc(x.qe ? x.qe.slice(0, 7) : '')} · ${esc(x.basis || '')} · <span class="y">NSE structured figures</span></div>` + table(x, true);
    else if (f && (isNum(f.revenue) || isNum(f.pat))) body += `<div class="rsm">${esc(f.period || '')} · ${esc(f.basis || '')} · <span class="y">${f.source === 'table' ? `read from the results table${f.page ? ' on ' + esc(f.page) : ''}; the figures add up${f.hl_pending ? ' · highlights to follow' : ''}`
          : (f.ocr ? 'scanned PDF, read by OCR and ' : 'read from the PDF by ') + esc(r.model || 'the model') + '; check before acting'}</span></div>` + table(f, false);
    if (!x && f && f.checks && f.checks.length) body += `<div class="dn" style="font-size:.9em">Check the PDF: ${esc(f.checks.join('; '))}.</div>`;
    if (f && f.highlights && f.highlights.length) body += '<ul class="rsl">' + f.highlights.map(h => (typeof h === 'string' ? `<li>${esc(h)}</li>` : `<li title="${esc('Filing says: “' + (h.quote || '') + '”')}">${esc(h.point)}</li>`)).join('') + '</ul>';
    if (!body) {
      body = r.state === 'error' ? `<div class="dim">Could not read this PDF (${esc(r.error || 'unknown')}). Open it above.</div>`
        : r.state === 'reading' ? '<div class="y">Reading the PDF now…</div>'
        : r.state === 'skipped' ? `<div class="dim">Not read: the table could not be read by code, and the model only reads filings under 10 hours old outside your names. ${r.xbrl ? '' : 'NSE’s own figures appear here once filed.'}</div>`
        : r.state === 'done' ? '<div class="dim">The model found no figures in this filing. Open the PDF above.</div>'
        : `<div class="dim">Waiting to be read${isNum(r.ahead) && r.ahead > 0 ? ` (${r.ahead} ahead; your names go first)` : ''}.</div>`;
    }
    return `<div class="rsc">${head}${body}</div>`;
  };
  return win => {
    win.body.className = 'body';
    win.body.innerHTML = '<style>.rsc{border-bottom:1px solid #333;padding:6px 2px 8px}.rsh{display:flex;gap:6px;align-items:baseline;flex-wrap:wrap}.rsh.hl{background:#2a1d08}.rsh .lnk{font-weight:bold}.rst{margin-left:auto;color:var(--dim);font-size:.9em}.rsm{color:var(--dim);font-size:.9em;margin:3px 0}.rs{border-collapse:collapse;margin:2px 0}.rs td,.rs th{padding:1px 10px 1px 0;text-align:right;white-space:nowrap}.rs td:first-child,.rs th:first-child{text-align:left;color:var(--dim)}.rs th{color:var(--dim);font-weight:normal}.rsl{margin:4px 0 0 16px;padding:0;color:#ddd}.rsl li{margin:1px 0}.vb{font-weight:bold;padding:0 6px;color:#000;margin-right:2px}.vb.vup{background:var(--up)}.vb.vdn{background:var(--dn)}.vb.vfl{background:var(--dim)}.rpx{color:var(--white)}</style>' +
      items.map(card).join('') + '<div class="note" style="padding:6px 2px">Every results filing on NSE or BSE is read the moment it is filed: the results table by code within seconds where it adds up, otherwise by your local model (scanned PDFs by OCR first). The badge compares the result with the company’s own last four quarters, or with last year where no history is on file; it is not a comparison with analyst estimates. Each point is backed by a quote from the filing: hover over it to see the words. Growth and margins are computed from the figures it extracts; NSE’s structured figures replace them once filed. Highlighted: your watchlist and funnel names, which are read first.</div>';
  };
});

def('RQ', 'Official Quarterly Results', 'Company', { sec: true }, async (w, a, sec) => {
  const want = (a[0] || '').toUpperCase().startsWith('S') ? 'Standalone' : (a[0] || '').toUpperCase().startsWith('C') ? 'Consolidated' : '';
  const d = await http(`/api/results/${enc(sec.symbol)}${want ? '?basis=' + want : ''}`);
  if (!d.rows.length) return `<div class="dim">NSE has no structured results on file for ${esc(sec.symbol)}.</div>`;
  w.setTabs(d.bases.map(b => ({ label: b, cmd: `RQ ${b}`, on: b === d.basis })));
  w.setRight(`₹ crore · ${d.basis} · from the XBRL ${esc(sec.symbol)} filed with NSE`);
  const R = d.rows, bank = R[R.length - 1].bank, periods = R.map(r => r.qe.slice(0, 7));
  const line = (label, key, unit = 'cr', bold = false) => ({ label, unit, bold, values: R.map(r => (isNum(r[key]) ? r[key] : null)) });
  const g = (label, key) => ({ label, unit: 'pct', values: R.map(r => (isNum(r[key]) ? +r[key].toFixed(1) : null)) });
  const rows = bank ? [
    { head: true, label: 'Income' }, line('Interest earned', 'interest_earned'), line('Interest expended', 'interest_expended'),
    line('Net interest income', 'nii', 'cr', true), g('NII growth YoY %', 'nii_yoy'), g('NII growth QoQ %', 'nii_qoq'), line('Other income', 'other_income'),
    { head: true, label: 'Profit' }, line('Operating profit before provisions', 'ppop', 'cr', true), g('PPOP growth YoY %', 'ppop_yoy'),
    line('Provisions', 'provisions'), line('Profit before tax', 'pbt'), line('Tax', 'tax'), line('Net profit', 'pat', 'cr', true),
    g('Net profit growth YoY %', 'pat_yoy'), g('Net profit growth QoQ %', 'pat_qoq'), line('EPS (₹)', 'eps', 'raw'), g('EPS growth YoY %', 'eps_yoy'),
  ] : [
    { head: true, label: 'Revenue' }, line('Revenue from operations', 'revenue', 'cr', true), g('Revenue growth YoY %', 'revenue_yoy'), g('Revenue growth QoQ %', 'revenue_qoq'),
    line('Other income', 'other_income'), line('Total expenses', 'expenses'),
    { head: true, label: 'Operating profit' }, line('EBITDA', 'ebitda', 'cr', true), { label: 'EBITDA margin %', unit: 'pct', values: R.map(r => (isNum(r.ebitda_m) ? +r.ebitda_m.toFixed(1) : null)) },
    g('EBITDA growth YoY %', 'ebitda_yoy'), line('Depreciation', 'dep'), line('Finance costs', 'finance'), line('Exceptional items', 'exceptional'),
    { head: true, label: 'Profit' }, line('Profit before tax', 'pbt'), line('Tax', 'tax'), line('Net profit', 'pat', 'cr', true),
    { label: 'Net margin %', unit: 'pct', values: R.map(r => (isNum(r.pat_m) ? +r.pat_m.toFixed(1) : null)) },
    g('Net profit growth YoY %', 'pat_yoy'), g('Net profit growth QoQ %', 'pat_qoq'), line('EPS (₹)', 'eps', 'raw'), g('EPS growth YoY %', 'eps_yoy'),
  ];
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = stmtTable(periods, rows.filter(r => r.head || r.values.some(isNum)), { corner: '₹ Cr · quarter ending' }) +
      `<div style="padding:0 8px 6px"><div class="note">Official figures from the structured results ${esc(sec.symbol)} filed with NSE (Integrated Filing from 2025, the earlier results service before). Filings: ${
        R.slice(-4).map(r => `<a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.qe.slice(0, 7))}</a>`).join(' · ')}</div></div>`;
  };
});

/* ============================================================ PHONE ALERTS (Telegram) */
def('GROWW', 'Live Prices (Groww)', 'System', {}, async (w) => {
  const d = await http('/api/groww');
  w.setRight(d.configured ? `Groww: ${esc(d.state)}` : 'not connected');
  const when = t => (t ? new Date(t * 1000).toLocaleString('en-IN', { hour12: false }) : '—');
  const stat = d.configured ? KV([['Status', d.state === 'live' ? '<span class="up">Live</span>' : `<span class="dn">${esc(d.state)}</span>`],
    ['Method', esc(d.method || '')], ['Names priced', N(d.symbols || 0, 0)], ['Last update', when(d.last)], ['Token made', when(d.token_made)],
    ['Last error', esc(d.error || 'none')]]) + `<div class="more"><button class="fld" data-act="growwreset">Disconnect Groww</button></div>` : '';
  return `<h4>Live prices from your Groww account</h4>
    <div class="note" style="padding:4px 8px">Uses Groww's Trade API, which needs an active Trading API subscription on your Groww account (Groww charges for it).
    Prices then update every 5 seconds during market hours for your watchlist, holdings, results in play and anything you look up; Yahoo stays as the fallback.
    The terminal only reads prices: it never places, changes or cancels orders. Your keys are stored encrypted on this computer.</div>
    ${stat}
    <h4>${d.configured ? 'Replace the keys' : 'Connect'}</h4>
    <div class="note" style="padding:2px 8px">Best: on Groww, open Trade API → API keys, create a key with TOTP, and copy the API key and the TOTP secret (the text under the QR code). It never expires.</div>
    <div style="padding:4px 8px;display:grid;gap:6px;max-width:560px">
      <input class="in wide" id="gw-key" placeholder="API key (TOTP token)" autocomplete="off" type="password">
      <input class="in wide" id="gw-totp" placeholder="TOTP secret" autocomplete="off" type="password">
      <div class="dim">or, instead of the two above, a daily access token (lapses at 6:00 every morning):</div>
      <input class="in wide" id="gw-tok" placeholder="Access token" autocomplete="off" type="password">
      <div><button class="fld" data-act="growwsave">Check and save</button> <span id="gw-msg" class="dim"></span></div>
    </div>`;
});
ACT.growwsave = async (w) => {
  const msg = document.getElementById('gw-msg');
  msg.textContent = 'Checking with Groww…';
  const body = { api_key: document.getElementById('gw-key').value, totp_secret: document.getElementById('gw-totp').value, access_token: document.getElementById('gw-tok').value };
  try {
    const r = await http('/api/groww', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    msg.textContent = r.ok ? `Connected. SBIN is ${r.price} on Groww.` : r.error;
    if (r.ok) setTimeout(() => w.go(null, 'GROWW', [], false, true), 1500);
  } catch (e) { msg.textContent = String(e.message || e); }
};
ACT.growwreset = async (w) => {
  await http('/api/groww', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reset: true }) });
  w.go(null, 'GROWW', [], false, true);
};

def('TG', 'Phone Alerts (Telegram)', 'System', {}, async (w, a) => {
  const A = a.map(x => x.toUpperCase());
  let msg = '';
  if (A[0] === 'TOKEN' && a[1]) {
    const r = await http('/api/telegram', jsonOpts('POST', { token: a[1] }));
    msg = r.ok ? `<div class="up">Token accepted for @${esc(r.bot)}. Now open Telegram, find @${esc(r.bot)} and send it any message (e.g. “hi”).</div>` : `<div class="err">${esc(r.error)}</div>`;
    w.cur.args = [];
  } else if (A[0] === 'TEST') { await http('/api/telegram', jsonOpts('POST', { test: true })); msg = '<div class="up">Test message sent — check your phone.</div>'; w.cur.args = []; }
  else if (['FILINGS', 'RESULTS'].includes(A[0]) && ['WATCHLIST', 'ALL', 'OFF'].includes(A[1])) { await http('/api/telegram', jsonOpts('POST', { [A[0].toLowerCase()]: A[1].toLowerCase() })); w.cur.args = []; }
  else if (['PRICE_ALERTS', 'DRHP', 'BRIEF'].includes(A[0]) && ['ON', 'OFF'].includes(A[1])) { await http('/api/telegram', jsonOpts('POST', { [A[0].toLowerCase()]: A[1] === 'ON' })); w.cur.args = []; }
  else if (A[0] === 'RESET') { await http('/api/telegram', jsonOpts('POST', { reset: true })); w.cur.args = []; }
  const s = await http('/api/telegram');
  w.refreshEvery(s.state === 'live' ? 0 : 4);
  const chip = (label, cmd, on) => fld(label, cmd, on);
  const steps = `<h4>Set up — about one minute</h4><ol class="steps">
    <li>On your phone, open Telegram and search for <b>@BotFather</b> (the official one, with a blue tick).</li>
    <li>Send it <span class="y">/newbot</span>, pick any name (e.g. “My Terminal Alerts”) and a username ending in “bot”.</li>
    <li>BotFather replies with a token like <span class="y">123456789:AA…</span>. Copy it and paste it here:
      <div style="margin:6px 0"><input class="in wide" data-run="TG TOKEN" placeholder="paste the bot token and press Enter" autocomplete="off"></div></li>
    <li>Open your new bot in Telegram and send it any message. The terminal connects within seconds.</li></ol>`;
  const live = s.state === 'live';
  return msg + `<div class="g2"><div><h4>Status</h4>${KV([
    ['Connection', live ? '<span class="up">Connected — alerts go to your Telegram</span>' : s.has_token ? `<span class="y">${esc(s.state)}</span>` : '<span class="dim">Not set up</span>'],
    ['Bot', s.bot ? '@' + esc(s.bot) : DASH], ['Alerts sent', N(s.sent, 0)], ['Last error', s.last_error ? esc(s.last_error) : DASH]])}
    ${live ? `<div class="btns" style="margin-top:6px">${fld('Send a test message', 'TG TEST', false)} ${fld('Disconnect', 'TG RESET', false)}</div>` : ''}</div>
    <div><h4>What to send you</h4>${KV([
      ['Exchange filings', ['watchlist', 'all', 'off'].map(v => chip(v === 'watchlist' ? 'my names' : v, `TG FILINGS ${v}`, s.filings === v)).join(' ')],
      ['Quarterly results', ['watchlist', 'all', 'off'].map(v => chip(v === 'watchlist' ? 'my names' : v, `TG RESULTS ${v}`, s.results === v)).join(' ')],
      ['Price alerts (ALRT)', chip('on', 'TG PRICE_ALERTS ON', s.price_alerts) + ' ' + chip('off', 'TG PRICE_ALERTS OFF', !s.price_alerts)],
      ['New DRHP / RHP on SEBI', chip('on', 'TG DRHP ON', s.drhp) + ' ' + chip('off', 'TG DRHP OFF', !s.drhp)],
      ['Morning brief at 08:45', chip('on', 'TG BRIEF ON', s.brief) + ' ' + chip('off', 'TG BRIEF OFF', !s.brief)],
    ])}<div class="note">“My names” = your watchlist, portfolio and research funnel. “All” filings can mean hundreds of messages a day.</div></div></div>` +
    (live ? '' : steps) + '<div class="note">Telegram bots are free. The token is stored only on this computer (data/telegram.json). Alerts stop when this computer is off.</div>';
});

/* ============================================================ RESEARCH FUNNEL (your process) */
const qflags = q => ({ sales: q.sales_g, ebitda: q.ebitda_g, pat: q.pat_g, ol: q.op_leverage, capex: q.capex_dep });
def('RF', 'Research Funnel & Portfolio', 'Market', {}, async (w, a) => {
  const A = a.map(x => x.toUpperCase());
  const TABS = [['ALL', 'Coverage universe'], ['WATCH', 'Watch'], ['RESEARCH', 'Research'], ['OWN', 'Portfolio (2-4-6-8)'], ['LOG', 'Review log']];
  let tab = TABS.some(t => t[0] === A[0]) ? A[0] : (w.st.RF || 'ALL'), msg = '';
  try {
    if (A[0] === 'ADD' && A[1]) { await resolveSec(A[1]); await http(`/api/funnel/${enc(A[1])}`, jsonOpts('PUT', { stage: ['WATCH', 'RESEARCH', 'OWN'].includes(A[2]) ? A[2] : 'WATCH' })); w.cur.args = [tab]; }
    else if (A[0] === 'STAGE' && A[1] && A[2]) { await http(`/api/funnel/${enc(A[1])}`, jsonOpts('PUT', { stage: A[2] })); w.cur.args = [tab]; }
    else if ((A[0] === 'W' || A[0] === 'WEIGHT') && A[1]) { await http(`/api/funnel/${enc(A[1])}`, jsonOpts('PUT', { weight: +A[2] || 0 })); w.cur.args = [tab]; }
    else if (A[0] === 'DEL' && A[1]) { await http(`/api/funnel/${enc(A[1])}`, { method: 'DELETE' }); w.cur.args = [tab]; }
  } catch (e) { msg = `<div class="err">${esc(e.message)}</div>`; }
  w.st.RF = tab;
  const [d, log] = await Promise.all([http('/api/funnel'), tab === 'LOG' ? http('/api/review') : null]);
  w.setTabs(TABS.map(([c, l]) => ({ label: `${l}${d.stage_counts[c] != null ? ' (' + d.stage_counts[c] + ')' : ''}`, cmd: `RF ${c}`, on: c === tab })));
  w.setRight('Coverage → Research → Portfolio · review on results · stored on this computer');
  const help = `<div class="note">Add: <span class="y">RF ADD SBIN</span> (or <span class="y">RF ADD SBIN RESEARCH</span>). Move: <span class="y">RF STAGE SBIN OWN</span>. Size: <span class="y">RF W SBIN 4</span> (2 starter · 4 confirmed · 6–8 high conviction · 10 rare). Remove: <span class="y">RF DEL SBIN</span>. Open a name and use <span class="y">TN</span> for its thesis note, 6-quarter table and review entries.</div>`;
  if (tab === 'LOG') {
    return msg + (log.length ? T([{ h: 'Date', v: r => esc(new Date(r.ts * 1000).toLocaleDateString('en-IN')) }, { h: 'Company', v: r => esc(r.symbol) },
      { h: 'Earning its place?', v: r => (r.earning === 'Y' ? '<span class="up">Yes</span>' : r.earning === 'N' ? '<span class="dn">No</span>' : DASH) },
      { h: 'Action', l: true, v: r => `<span class="y">${esc(r.action)}</span>` }, { h: 'Reason / KPI update', l: true, cls: 'wrap', v: r => esc([r.reason, r.kpi, r.correction].filter(Boolean).join(' · ')) }],
    log, { cmd: r => `${r.symbol} TN` }) : '<div class="dim">No review entries yet. Open a holding, run TN, and add one with  TN REVIEW Y HOLD results in line.</div>') + help;
  }
  const rows = d.rows.filter(r => tab === 'ALL' ? r.stage !== 'DROP' : r.stage === tab).map(r => ({ ...r, ...qflags(r.q), r1m: r.px.r1m, r1y: r.px.r1y, from_hi: r.px.from_hi }));
  if (!rows.length) return msg + `<div class="dim">Nothing in this stage yet.</div>` + help;
  const yes = v => (v == null ? DASH : v ? '<span class="up">✓</span>' : '<span class="dn">✗</span>');
  const base = [{ h: 'Company', k: 'symbol', v: r => `${esc(r.symbol)} <span class="dim">${esc(short(r.name, 20))}</span>` },
    { h: 'Sector', k: 'sector', l: true, v: r => `<span class="dim">${esc(short(r.sector, 18))}</span>` },
    ...(tab === 'ALL' ? [{ h: 'Stage', k: 'stage', l: true, v: r => `<span class="y">${esc(r.stage)}</span>` }] : []),
    { h: 'Sales g', k: 'sales', v: r => P(r.sales, 0) }, { h: 'EBITDA g', k: 'ebitda', v: r => P(r.ebitda, 0) }, { h: 'Op lev', v: r => yes(r.ol) },
    { h: 'PAT g', k: 'pat', v: r => P(r.pat, 0) }, { h: 'Capex/Dep', k: 'capex', v: r => X(r.capex) }, { h: '1M', k: 'r1m', v: r => P(r.r1m, 1) }, { h: 'Fr 52wH', k: 'from_hi', v: r => P(r.from_hi, 1) }];
  if (tab === 'OWN') {
    const warn = [d.own_count < 20 ? `${d.own_count} names — the method calls for at least ~20` : '', Math.abs(d.own_weight - 100) > 0.5 ? `weights add up to ${N(d.own_weight, 0)}%` : ''].filter(Boolean);
    const cols = [...base.slice(0, 2), { h: 'Weight', k: 'weight', v: r => (r.weight ? `<span class="y">${N(r.weight, 0)}%</span>` : DASH) },
      { h: 'Conviction', l: true, v: r => esc(r.conviction || '') }, ...base.slice(2, 7), { h: 'Thesis', l: true, cls: 'wrap', v: r => esc(r.thesis_line || '') },
      { h: 'Watch', l: true, v: r => esc(short(r.key_variable || '', 24)) }, { h: 'Exit trigger', l: true, v: r => esc(short(r.exit_trigger || '', 24)) }];
    return msg + `<div class="g3"><div><h4>Portfolio</h4>${KV([['Names', N(d.own_count, 0)], ['Total weight', N(d.own_weight, 0) + '%'],
      ['Check', warn.length ? `<span class="y">${esc(warn.join('; '))}</span>` : '<span class="up">OK</span>']])}</div>
      <div><h4>Sector weights</h4>${T([{ h: 'Sector', v: r => esc(short(r[0], 24)) }, { h: 'Weight', v: r => N(r[1], 0) + '%', cls: 'heat', style: r => heat(r[1], 40) }], Object.entries(d.sectors).sort((x, y) => y[1] - x[1]))}</div>
      <div><h4>Sizing</h4>${KV([['2%', 'Starter / testing'], ['4%', 'Thesis confirmed (default)'], ['6–8%', 'High conviction, results validate'], ['10%', 'Rare, exceptional']])}</div></div>` +
      T(cols, sortRows(rows, w.sort, 'weight'), { sort: w.sort, cmd: r => `${r.symbol} TN` }) + help;
  }
  return msg + T(base, sortRows(rows, w.sort, 'sales'), { sort: w.sort, cmd: r => `${r.symbol} TN` }) +
    '<div class="note">Quality flags from the latest official quarter vs the same quarter last year: sales growth, EBITDA growth, operating leverage (EBITDA growing faster than sales), PAT growth; capex/depreciation from the latest annual cash flow (above 1 = investing).</div>' + help;
});

def('TN', 'Thesis Note & 6-Quarter Review', 'Company', { sec: true }, async (w, a, sec) => {
  const s = sec.symbol, A = a.map(x => x.toUpperCase()), text = a.slice(1).join(' ');
  if (A[0] === 'STAGE' && A[1]) await http(`/api/funnel/${enc(s)}`, jsonOpts('PUT', { stage: A[1] }));
  else if (A[0] === 'W') await http(`/api/funnel/${enc(s)}`, jsonOpts('PUT', { weight: +A[1] || 0 }));
  else if (['LINE', 'KEY', 'EXIT'].includes(A[0])) await http(`/api/funnel/${enc(s)}`, jsonOpts('PUT', { [{ LINE: 'thesis_line', KEY: 'key_variable', EXIT: 'exit_trigger' }[A[0]]]: text }));
  else if (A[0] === 'REVIEW' && A[1]) await http('/api/review', jsonOpts('POST', { symbol: s, earning: A[1] === 'Y' ? 'Y' : 'N', action: (A[2] || '').toUpperCase(), reason: a.slice(3).join(' ') }));
  if (A.length) w.cur.args = [];
  const [d, cc] = await Promise.all([http(`/api/thesis/${enc(s)}`), http(`/api/concalls?symbol=${enc(s)}`).catch(() => ({ items: [] }))]);
  const f = d.funnel || {};
  w.setRight('Read the last 5–6 quarters first, then write; notes save as you type');
  const qs = d.quarters, bank = qs.length && qs[qs.length - 1].bank;
  const qrows = qs.length ? stmtTable(qs.map(r => r.qe.slice(0, 7)), (bank ? [
    { label: 'NII', unit: 'cr', values: qs.map(r => r.nii) }, { label: 'NII YoY %', unit: 'pct', values: qs.map(r => r.nii_yoy && +r.nii_yoy.toFixed(1)) },
    { label: 'PPOP', unit: 'cr', values: qs.map(r => r.ppop) }, { label: 'Provisions', unit: 'cr', values: qs.map(r => r.provisions) },
  ] : [
    { label: 'Revenue', unit: 'cr', values: qs.map(r => r.revenue) }, { label: 'Revenue YoY %', unit: 'pct', values: qs.map(r => r.revenue_yoy && +r.revenue_yoy.toFixed(1)) },
    { label: 'EBITDA margin %', unit: 'pct', values: qs.map(r => r.ebitda_m && +r.ebitda_m.toFixed(1)) },
  ]).concat([{ label: 'PAT', unit: 'cr', values: qs.map(r => r.pat) }, { label: 'PAT YoY %', unit: 'pct', values: qs.map(r => r.pat_yoy && +r.pat_yoy.toFixed(1)) }]), { corner: '₹ Cr' })
    : '<div class="dim">No official quarterly data yet — open RQ once to load it.</div>';
  const calls = (cc.items || []).slice(0, 6);
  const stageBtns = ['WATCH', 'RESEARCH', 'OWN', 'DROP'].map(x => fld(x, `TN STAGE ${x}`, f.stage === x)).join('');
  const wBtns = [2, 4, 6, 8, 10].map(x => fld(x + '%', `TN W ${x}`, f.weight === x)).join('') + fld('clear', 'TN W 0', false);
  return win => {
    win.body.innerHTML = `<div class="fields" style="margin:-6px -8px 6px"><label>Stage</label>${stageBtns}<label>Weight</label>${wBtns}
      <span class="sp"></span><span class="dim">${f.conviction ? esc(f.conviction) + ' conviction' : ''}</span></div>
      <div class="kv inputs">${[['LINE', 'Thesis in one line', f.thesis_line], ['KEY', 'Key variable to watch', f.key_variable], ['EXIT', 'Exit trigger', f.exit_trigger]].map(([k, l, v]) =>
        `<span>${l}</span><span><input class="in wide" data-run="TN ${k}" value="${esc(v || '')}" placeholder="type and press Enter"></span>`).join('')}</div>
      <h4>Last six quarters <small>official, from NSE filings</small></h4>${qrows}
      <h4>Concall transcripts <small>${calls.length ? 'read these in order before writing' : ''}</small></h4>${calls.length ? calls.map(c => `<div>${esc(c.published.slice(0, 10))} · <a href="${esc(c.link)}" target="_blank" rel="noopener">transcript (${c.pages} pages)</a> · <span class="lnk" data-cmd="AI SRC cc:${esc(c.link)}">ask AI</span></div>`).join('') : '<div class="dim">None in the library yet for this company — they are fetched in the background for your watchlist, portfolio and funnel names.</div>'}
      <h4>Thesis note <small>saved on this computer as you type <span class="state"></span></small></h4>
      <div class="thesis">${d.sections.map(x => `<label>${esc(x)}</label><textarea data-sec="${esc(x)}" rows="3">${esc(d.body[x] || '')}</textarea>`).join('')}</div>
      <h4>Review log</h4>${d.log.length ? T([{ h: 'Date', v: r => esc(new Date(r.ts * 1000).toLocaleDateString('en-IN')) }, { h: 'Earning its place?', v: r => (r.earning === 'Y' ? '<span class="up">Yes</span>' : '<span class="dn">No</span>') },
        { h: 'Action', l: true, v: r => `<span class="y">${esc(r.action)}</span>` }, { h: 'Reason', l: true, cls: 'wrap', v: r => esc(r.reason) }], d.log) : '<div class="dim">No entries yet.</div>'}
      <div class="note">Add a review: <span class="y">TN REVIEW Y HOLD sales and margins on track</span> or <span class="y">TN REVIEW N TRIM operating leverage not coming through</span>. Exit signals in the method: sales growth slowing, no operating leverage, PAT growth slowing, management complacency, an event that damages long-term economics.</div>`;
    const state = $('.state', win.body);
    let timer;
    win.body.addEventListener('input', ev => {
      if (!ev.target.matches('textarea[data-sec]')) return;
      state.textContent = '· editing…';
      clearTimeout(timer);
      timer = setTimeout(async () => {
        const body = {};
        win.body.querySelectorAll('textarea[data-sec]').forEach(t => { body[t.dataset.sec] = t.value; });
        try { await http(`/api/thesis/${enc(s)}`, jsonOpts('PUT', body)); state.textContent = '· saved'; } catch (e) { state.textContent = '· save failed'; }
      }, 700);
    });
    win.cleanup = () => clearTimeout(timer);
  };
});

/* ============================================================ CONCALL LIBRARY */
const snip = s => esc(s).replace(/\[\[/g, '<mark>').replace(/\]\]/g, '</mark>');
function concallSearch(d) {
  if (d.error) return `<div class="err">${esc(d.error)}</div>`;
  if (!d.items.length) return '<div class="dim" style="padding:4px 8px">No transcript in the library mentions that.</div>';
  return T([{ h: 'Company', v: r => esc(r.symbol) }, { h: 'Call', v: r => `<span class="dim">${esc(r.published.slice(0, 10))}</span>` },
    { h: 'What was said', l: true, cls: 'wrap', v: r => `${snip(r.snippet)} <a href="${esc(r.link)}" target="_blank" rel="noopener">transcript</a> · <span class="lnk" data-cmd="AI SRC cc:${esc(r.link)}">ask AI</span>` }], d.items);
}
def('CC', 'Concall Transcripts', 'Company', { sec: true }, async (w, a, sec) => {
  const q = (a[0] || '').toUpperCase() === 'FIND' ? a.slice(1).join(' ') : '';
  const [lib, res] = await Promise.all([http(`/api/concalls?symbol=${enc(sec.symbol)}`), q ? http(`/api/concalls/search?symbol=${enc(sec.symbol)}&q=${enc(q)}`) : null]);
  w.setRight(`${lib.items.length} transcripts stored${lib.pending ? ` · ${lib.pending} still to read` : ''} · searchable`);
  const box = fields(`<label>Search ${esc(sec.symbol)}’s calls</label><input class="in wide" data-run="CC FIND" value="${esc(q)}" placeholder="e.g. margin guidance · capex · “order book”" autocomplete="off">`);
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = box + (q ? concallSearch(res) : '') + '<h4 style="margin:6px 0 2px">Library</h4>' + (lib.items.length ? T([
      { h: 'Call', v: r => esc(r.published.slice(0, 10)) }, { h: 'Pages', v: r => r.pages },
      { h: '', l: true, v: r => `<a href="${esc(r.link)}" target="_blank" rel="noopener">open PDF</a> · <span class="lnk" data-cmd="AI SRC cc:${esc(r.link)}">ask AI about this call</span>` }], lib.items)
      : `<div class="dim" style="padding:4px 8px">No transcripts stored for ${esc(sec.symbol)} yet. ${lib.pending ? 'They are being fetched in the background.' : 'Add the company to your watchlist or funnel and the last eight are fetched automatically.'}</div>`);
  };
});
def('CALLS', 'Concall Calendar & Search', 'Market', {}, async (w, a) => {
  const q = (a[0] || '').toUpperCase() === 'FIND' ? a.slice(1).join(' ') : '';
  const [up, lib, res] = await Promise.all([http('/api/concalls/upcoming'), http('/api/concalls'), q ? http(`/api/concalls/search?q=${enc(q)}`) : null]);
  const bf = lib.backfill || {};
  w.setRight(`${lib.stored || lib.items.length} transcripts in the library${bf.left ? ` · reading all companies since 2021: ${N(bf.left, 0)} to go${bf.eta_h ? `, about ${N(bf.eta_h, 0)} h` : ''}` : ''} · calendar from company intimations`);
  const box = fields(`<label>Search every stored transcript</label><input class="in wide" data-run="CALLS FIND" value="${esc(q)}" placeholder="e.g. “price hike” · capacity utilisation · US tariff" autocomplete="off">`);
  return win => {
    win.body.className = 'body flush';
    win.body.innerHTML = box + (q ? concallSearch(res) : '') + `<h4 style="margin:6px 0 2px">Upcoming calls <small>next 10 days; your names highlighted</small></h4>` + (up.length ? T([
      { h: 'Date', v: r => `<span class="${r.date === TODAY ? 'y' : 'w'}">${esc(r.date.slice(5))}</span>` },
      { h: 'Company', l: true, v: r => (r.symbol ? esc(r.symbol) : `<span class="dim">${esc(short(r.company, 26))}</span>`) },
      { h: 'Details', l: true, cls: 'wrap', v: r => `${esc(r.summary.replace(/^.*?has informed the Exchange (about|regarding)\s*/i, ''))} ${r.link ? `<a href="${esc(r.link)}" target="_blank" rel="noopener">intimation</a>` : ''}` }],
    up, { sym: r => r.symbol, cls: r => (r.follow ? 'hl' : '') }) : '<div class="dim" style="padding:4px 8px">No upcoming calls found in recent intimations.</div>');
  };
});

/* ============================================================ MORNING BRIEF */
def('BRIEF', 'Morning Brief', 'Market', {}, async (w) => {
  const [b, cues] = await Promise.all([http('/api/brief'), http('/api/cues').catch(() => null)]);
  w.setRight(`Since the last close (${b.since.slice(0, 16)}) · built ${b.generated} · sent to your phone at 08:45 on weekdays if Telegram is on`);
  w.refreshEvery(120);
  const sec = (title, body) => `<h4>${title}</h4>${body}`;
  const none = t => `<div class="dim">${t}</div>`;
  const resRows = rows => T([{ h: 'Company', v: r => esc(r.symbol) }, { h: 'Revenue YoY', v: r => P(r.bank ? r.nii_yoy : r.revenue_yoy, 1) },
    { h: 'EBITDA m', v: r => (isNum(r.ebitda_m) ? N(r.ebitda_m, 1) + '%' : DASH) }, { h: 'PAT YoY', v: r => P(r.pat_yoy, 1) }], rows, { cmd: r => `${r.symbol} RQ` });
  return `<div class="g2"><div>` +
    sec('Global cues', cues ? T([{ h: '', v: r => esc(r.label) }, { h: 'Last', v: r => N(r.last) }, { h: 'Chg', v: r => P(r.chg) }], cues.cues) : none('Unavailable')) +
    sec(`Results on your names <small>${b.results_count} companies reported in all</small>`, b.results_followed.length ? resRows(b.results_followed) : none('None of your names reported since the last close.')) +
    sec('Biggest profit swings, all results', b.results_top.length ? resRows(b.results_top) : none('No results since the last close.')) +
    sec('Today and tomorrow', b.events.length ? T([{ h: 'Date', v: r => esc(r.date.slice(5)) }, { h: 'Company', l: true, v: r => esc(r.symbol || short(r.company, 22)) },
      { h: 'Event', l: true, v: r => `<span class="y">${esc(r.kind)}</span>` }], b.events.filter(e => b.followed.includes(e.symbol)).concat(b.events.filter(e => !b.followed.includes(e.symbol))).slice(0, 20), { sym: r => r.symbol, cls: r => (b.followed.includes(r.symbol) ? 'hl' : '') }) : none('Nothing recorded.')) +
    `</div><div>` +
    sec(`Filings on your names <small>${b.filings.length}</small>`, b.filings.length ? filingRows({ items: b.filings, feeds: { ANN: 'Announcement', RES: 'Results', BM: 'Board meeting', CA: 'Corp action', INS: 'Insider trade', BSE: 'BSE' } }, true) : none('None since the last close.')) +
    sec('New on SEBI', b.offers.length ? b.offers.map(o => `<div><span class="lnk" data-cmd="IPO DOC ${esc(o.id)}">${esc(o.company)}</span> · <span class="y">${esc(o.doc_type)}</span></div>`).join('') : none('No new offer documents.')) +
    sec('Your names in the news', b.news.length ? newsRows(b.news, 15) : none('No headlines naming your companies.')) +
    sec('RedBox & Walter Bloomberg overnight', b.social.length ? newsRows(b.social, 15) : none('Nothing new.')) +
    `</div></div><div class="note">“Your names” = watchlist, portfolio and research funnel.</div>`;
});

/* ============================================================ LIVE EXCEL LINK */
def('XL', 'Live Excel Link', 'System', {}, async (w) => {
  const base = location.origin;
  const sym = (w.sec && w.sec.type === 'eq' && w.sec.symbol) || 'SBIN';
  const links = [['Watchlist with prices and valuation', '/x/watchlist.csv'], ['Portfolio with gain/loss', '/x/portfolio.csv'], ['Research funnel with quality flags', '/x/funnel.csv'],
    ['Nifty 500 with prices and valuation', '/x/universe.csv'], [`Official quarterly results — ${sym}`, `/x/results/${sym}.csv`], [`Annual income statement — ${sym}`, `/x/financials/${sym}.csv?kind=income`],
    [`Balance sheet — ${sym}`, `/x/financials/${sym}.csv?kind=balance`], [`Cash flow — ${sym}`, `/x/financials/${sym}.csv?kind=cashflow`], [`Ratios — ${sym}`, `/x/financials/${sym}.csv?kind=ratios`],
    [`All NSE filings — ${sym}`, `/x/filings/${sym}.csv`], ['Any symbols you list', '/x/quotes.csv?symbols=RELIANCE,TCS,INFY']];
  w.setRight('Excel pulls these straight from the terminal; Data → Refresh All updates them');
  return `<h4>Links <small>replace ${esc(sym)} with any symbol</small></h4>` + T([{ h: 'Data', l: true, v: r => esc(r[0]) },
    { h: 'Link for Excel', l: true, v: r => `<span class="y">${esc(base + r[1])}</span>` },
    { h: '', v: r => `<button class="fld" data-act="copy" data-t="${esc(base + r[1])}">copy</button> <a href="${esc(r[1])}" download>download</a>` }], links) +
    `<h4>How to use in Excel (one time per link)</h4><ol class="steps"><li>In Excel: <b>Data → Get Data → From Other Sources → From Web</b> (older Excel: Data → From Web).</li>
    <li>Paste a link from above and click OK, then <b>Load</b>. The table appears in a new sheet.</li>
    <li>Point your model’s formulas at that sheet. Whenever you want fresh numbers: <b>Data → Refresh All</b> (or set it to refresh every few minutes under Query Properties).</li></ol>
    <div class="note">Works while the terminal is running on this computer. Figures: prices and valuation from Yahoo (delayed); results from NSE XBRL; filings from NSE.</div>`;
});
ACT.copy = async (w, el) => { try { await navigator.clipboard.writeText(el.dataset.t); el.textContent = 'copied'; } catch (e) { el.textContent = 'select and copy manually'; } };

/* ============================================================ AI READING ASSISTANT */
ACT.fastsave = async (w) => {
  const msg = document.getElementById('fa-msg');
  msg.textContent = 'Checking the key…';
  try {
    const r = await http('/api/ai/fast', jsonOpts('POST', { provider: document.getElementById('fa-prov').value, key: document.getElementById('fa-key').value }));
    msg.textContent = r.ok ? `On: ${r.provider} ${r.model} answered the test in ${r.seconds}s.${r.skipped && r.skipped.length ? ' (no free allowance on: ' + r.skipped.join(', ') + ')' : ''}` : r.error;
    if (r.ok) setTimeout(() => w.go(null, 'AI', [], false, true), 1500);
  } catch (e) { msg.textContent = String(e.message || e); }
};

def('AI', 'AI Reading Assistant', 'System', {}, async (w, a) => {
  const st = w.st.AI = w.st.AI || { src: '', job: null };
  const first = (a[0] || '').toUpperCase();
  let msg = '';
  if (first === 'MODEL' && a[1]) { await http('/api/ai', jsonOpts('POST', { model: a.slice(1).join(' ') })); w.cur.args = []; }
  else if (first === 'SRC' && a[1]) { st.src = a.slice(1).join(' '); st.job = null; w.cur.args = []; }
  else if (first === 'Q' && a[1]) {
    w.cur.args = [];
    if (!st.src) msg = '<div class="err">Pick a document first: click “ask AI” next to a filing, transcript or DRHP.</div>';
    else {
      try { st.job = (await http('/api/ai', jsonOpts('POST', { src: st.src, question: a.slice(1).join(' ') }))).job; }
      catch (e) { msg = `<div class="err">${esc(e.message)}</div>`; }
    }
  }
  if (first === 'FAST' && /^(ON|OFF)$/i.test(a[1] || '')) { await http('/api/ai/fast', jsonOpts('POST', { enabled: a[1].toUpperCase() === 'ON' })); w.cur.args = []; }
  if (first === 'FAST' && (a[1] || '').toUpperCase() === 'FORGET') { await http('/api/ai/fast', jsonOpts('POST', { forget: true })); w.cur.args = []; }
  const [s, past, fast] = await Promise.all([http('/api/ai'), st.src ? http(`/api/ai/history?src=${enc(st.src)}`) : [], http('/api/ai/fast').catch(() => ({}))]);
  w.setRight(fast.enabled ? `Fast mode: ${esc((fast.providers[fast.provider] || {}).label || fast.provider)} ${esc(fast.model)} · local ${esc(s.model)} as backup`
    : s.reachable ? `Ollama on this computer · model ${s.model} · free, nothing leaves this PC` : 'Ollama is not running');
  const fastHtml = fast.has_key
    ? `<div class="fb" style="margin:4px 0"><label>Fast mode</label>${fld('On', 'AI FAST ON', fast.enabled)}${fld('Off (local only)', 'AI FAST OFF', !fast.enabled)}
       <span class="dim">${esc((fast.providers[fast.provider] || {}).label || '')} ${esc(fast.model || '')} · ${N(fast.answered || 0, 0)} answered${fast.fallbacks ? ` · ${fast.fallbacks} fell back to local` : ''}${fast.last_error ? ' · last error: ' + esc(fast.last_error) : ''}</span>
       <span class="lnk" data-cmd="AI FAST FORGET">remove key</span></div>`
    : `<details style="margin:4px 0"><summary class="y" style="cursor:pointer">Fast mode: answers in 1–2 seconds with a free online model</summary>
       <div class="note" style="padding:4px 0">Create a free key yourself, then paste it here. Groq: <a href="https://console.groq.com/keys" target="_blank" rel="noopener">console.groq.com/keys</a> · Google Gemini: <a href="https://aistudio.google.com/apikey" target="_blank" rel="noopener">aistudio.google.com/apikey</a>.
       Only the passages chosen for your question are sent (public filings and transcripts). Your local model stays as the backup and keeps doing the background work. The key is stored encrypted on this PC.</div>
       <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center"><select class="in" id="fa-prov"><option value="groq">Groq</option><option value="gemini">Google Gemini</option></select>
       <input class="in wide" id="fa-key" type="password" placeholder="Paste the API key" autocomplete="off" style="min-width:280px">
       <button class="fld" data-act="fastsave">Check and switch on</button> <span id="fa-msg" class="dim"></span></div></details>`;
  const models = s.models.length ? fields(`<label>Model</label>${s.models.map(m => fld(m, `AI MODEL ${m}`, m === s.model)).join('')}`) : '';
  const down = s.reachable ? (s.model_present ? '' : `<div class="err">The model ${esc(s.model)} is not installed — pick one above.</div>`)
    : '<div class="err">Ollama is not running. Start the Ollama app (it sits in the system tray), then reload this window.</div>';
  const srcName = st.src.startsWith('drhp:') ? 'SEBI offer document' : st.src.startsWith('cc:') ? 'concall transcript' : st.src ? st.src.split('/').pop() : '';
  const answerHtml = t => esc(t).replace(/\n/g, '<br>');
  const pastHtml = past.filter(p => !st.job || p.id !== st.job).map(p => `<div class="ai-q">Q: ${esc(p.question)}</div><div class="ai-a">${answerHtml(p.answer)}</div><div class="note">${esc(p.model)} · ${p.seconds}s · passages from pages ${esc((p.pages || '').replace(/p/g, ''))} · ${esc(new Date(p.ts * 1000).toLocaleString('en-IN', { hour12: false }))}</div>`).join('');
  return win => {
    win.body.innerHTML = msg + fastHtml + models + down + `<h4>Document</h4>${st.src ? `<div><span class="y">${esc(srcName)}</span> ${st.src.startsWith('http') ? `<a href="${esc(st.src)}" target="_blank" rel="noopener">open</a>` : ''}</div>` : '<div class="dim">None chosen. Click “ask AI” next to any filing (CF, CN), concall transcript (CC, CALLS, TN) or SEBI document (IPO).</div>'}
      ${st.src && (s.enabled || fast.enabled) ? `<div style="margin:6px 0"><input class="in wide" data-run="AI Q" placeholder="Ask about this document, e.g. What margin guidance did management give? What are the objects of the issue?" autocomplete="off"></div>` : ''}
      <div class="ai-live"></div>${pastHtml}
      <div class="note">Runs on your own computer with Ollama, so it is free and private. The terminal picks the passages most relevant to your question and the model answers only from them, citing pages. A small local model can miss things or get numbers wrong — check key figures on the cited pages. Research support, not investment advice.</div>`;
    const live = $('.ai-live', win.body);
    if (!st.job) return;
    let stopped = false, misses = 0;
    const tick = async () => {
      if (stopped) return;
      let j;
      try { j = await http(`/api/ai/job/${st.job}`); misses = 0; }
      catch (e) {
        if (/no longer running/.test(e.message)) { live.innerHTML = `<div class="err">${esc(e.message)}</div>`; st.job = null; return; }
        misses++;
        live.querySelector('.ai-stage') ? live.querySelector('.ai-stage').textContent = 'Reconnecting to the terminal…' : null;
        return setTimeout(tick, Math.min(10000, 1500 * misses));
      }
      const elapsed = Math.round(Date.now() / 1000 - j.started);
      live.innerHTML = `<div class="ai-q">Q: ${esc(j.question)}</div>` + (j.state === 'error' ? `<div class="err">${esc(j.error)}</div>`
        : `<div class="ai-a">${answerHtml(j.answer) || '<span class="dim">…</span>'}</div><div class="note ai-stage">${j.state === 'done'
          ? `${esc(j.model)} · ${j.seconds}s · passages from pages ${esc((j.pages_used || []).map(p => p.slice(1)).join(', '))}` : `${esc(j.stage)} · ${elapsed}s`}</div>`);
      if (j.state === 'running') setTimeout(tick, 1200);
    };
    tick();
    win.cleanup = () => { stopped = true; };
  };
});

boot();
