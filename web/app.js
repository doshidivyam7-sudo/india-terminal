'use strict';
/* India Terminal — core: formatting, windows, layout, the command line, autocomplete.
   Functions (DES, GP, FA …) are registered in fn.js. */

/* ---------- helpers ---------- */
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g,
  c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const enc = encodeURIComponent;
const TODAY = new Date().toLocaleDateString('en-CA');

async function http(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json().catch(() => null);
  if (!r.ok) throw new Error((body && body.detail) || `HTTP ${r.status}`);
  return body;
}
const jsonOpts = (method, data) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
async function nse(tool, args) {
  const d = await http(`/api/nse/${tool}`, jsonOpts('POST', args));
  if (d && d.error) throw new Error(d.error);
  return d;
}
const settle = ps => Promise.allSettled(ps).then(rs => rs.map(r => (r.status === 'fulfilled' ? r.value : null)));
const store = {
  get(k, fallback) { try { const v = JSON.parse(localStorage.getItem(k)); return v == null ? fallback : v; } catch (e) { return fallback; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* storage unavailable */ } },
  del(k) { try { localStorage.removeItem(k); } catch (e) { /* storage unavailable */ } },
  keys(prefix) { try { return Object.keys(localStorage).filter(k => k.startsWith(prefix)); } catch (e) { return []; } },
};

const isNum = x => typeof x === 'number' && isFinite(x);
const DASH = '<span class="dim">—</span>';
const N = (x, d = 2) => (isNum(x) ? x.toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d }) : DASH);
const cls = x => (x > 0 ? 'up' : x < 0 ? 'dn' : '');
const P = (x, d = 2) => (isNum(x) ? `<span class="${cls(x)}">${x > 0 ? '+' : ''}${N(x, d)}%</span>` : DASH);
const X = (x, d = 1) => (isNum(x) ? N(x, d) + 'x' : DASH);
const PC = (x, d = 1) => (isNum(x) ? N(x * 100, d) + '%' : DASH);        // fraction -> percent
const PCC = (x, d = 1) => (isNum(x) ? P(x * 100, d) : DASH);              // fraction -> coloured percent
const CR = x => (isNum(x) ? N(x / 1e7, 0) : DASH);                        // rupees -> crore
const VOL = x => (!isNum(x) ? DASH : x >= 1e7 ? N(x / 1e7) + ' Cr' : x >= 1e5 ? N(x / 1e5) + ' L' : N(x, 0));
const ago = ts => {
  if (!ts) return '';
  const m = Math.max(0, (Date.now() / 1000 - ts) / 60);
  return m < 60 ? Math.round(m) + 'm' : m < 1440 ? Math.round(m / 60) + 'h' : Math.round(m / 1440) + 'd';
};
const KV = pairs => '<div class="kv">' + pairs.map(([k, v]) => `<span>${esc(k)}</span><span>${v}</span>`).join('') + '</div>';

/* Table builder. cols: {h, v(r), k? (sort key), l? (left), cls?, style?(r)} */
function T(cols, rows, o = {}) {
  const s = o.sort;
  const head = cols.map(c => `<th class="${c.l ? 'l ' : ''}${c.k ? 's' : ''}"${c.k ? ` data-sort="${c.k}"` : ''}>${c.h}${
    s && c.k && s.key === c.k ? (s.dir > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('');
  const body = rows.map(r => {
    const sym = o.sym && o.sym(r), cmd = o.cmd && o.cmd(r), rc = o.cls && o.cls(r);
    return `<tr${sym ? ` data-sym="${esc(sym)}"` : ''}${cmd ? ` data-cmd="${esc(cmd)}"` : ''}${rc ? ` class="${rc}"` : ''}>` +
      cols.map(c => `<td class="${c.l ? 'l' : ''}${c.cls ? ' ' + c.cls : ''}"${c.style ? ` style="${c.style(r)}"` : ''}>${c.v(r)}</td>`).join('') + '</tr>';
  }).join('');
  return `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}
function sortRows(rows, sort, defKey, defDir = -1) {
  const key = sort ? sort.key : defKey, dir = sort ? sort.dir : defDir;
  if (!key) return rows;
  return [...rows].sort((a, b) => {
    const x = a[key], y = b[key];
    if (x == null || y == null) return (x == null) - (y == null);
    return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
  });
}
const heat = (v, full) => (isNum(v)
  ? `background:rgba(${v >= 0 ? '0,150,90' : '200,40,40'},${Math.min(1, Math.abs(v) / full) * 0.75 + 0.08})` : '');

/* ---------- function registry ---------- */
const FN = {};
function def(code, name, group, o, run) { FN[code] = { code, name, group, sec: !!o.sec, index: !!o.index, hidden: !!o.hidden, run }; }
/* One line on what each function gives you: shown in the search list and the security menu. */
const FDESC = {
  DES: 'Business, price, valuation, 4-year summary, upcoming events and latest filings on one page',
  GP: 'Chart from intraday to 30 years with 50/200-day averages; compare with Nifty',
  FA: 'Full income statement, balance sheet, cash flow, 50 ratios and quarterly trend',
  RV: 'Valuation against industry peers, with peer median and premium or discount',
  DCF: 'Discounted cash flow on your assumptions, sensitivity table, and the growth today’s price implies',
  TA: 'Trend, momentum, volatility, pivot levels, drawdown and beta',
  SEAG: 'Month-by-month returns for every year: seasonality at a glance',
  REL: 'Rebased performance chart against other stocks and the Nifty',
  CN: 'Exchange filings and news headlines for the company',
  CACS: 'Dividends, bonuses, splits and other corporate actions',
  COMP: 'Returns, beta and correlation against an index',
  HP: 'Daily price and volume table',
  NOTE: 'Your own research notes on the company',
  WEI: 'Indian indices with valuations, global cues, sector leaders by period',
  MOST: 'Gainers, losers, turnover and volume surges in the Nifty 500',
  IMAP: 'Sector heat map of the Nifty 500',
  EQS: 'Screen the Nifty 500: presets, or your own rule e.g. EQS WHERE pe<20 roe>18',
  MEMB: 'Members of an index',
  CF: 'Live stream of NSE filings; filter to your watchlist',
  FS: 'Search every NSE filing since 2020 by word, phrase, company and date',
  EVTS: 'Upcoming results, board meetings and ex-dates',
  N: 'Live news from 70 feeds: broadcasters, papers, wires, regulators, results, deals, commodities; filter to your watchlist',
  IPO: 'New DRHPs, RHPs and prospectuses from SEBI within 30 seconds, each with a first-read analysis',
  XT: 'Live X timeline of any account (e.g. RedBox India, Walter Bloomberg) via X’s free official embed',
  FLAG: 'Governance red flags filed by this company since 2020: auditor and CFO exits, rating cuts, defaults, delayed results',
  FLAGS: 'Red flags the moment they are filed, all companies: auditor resignations, KMP exits, rating cuts, defaults, pledges',
  SHP: 'Who owns it: promoters, FPIs, DIIs, mutual funds, every 1%+ holder over 6 quarters, plus pledges, deals and SAST',
  OWN: 'Biggest shareholding moves, promoter pledges, bulk and block deals, SAST disclosures across the market',
  GUID: 'What management guided in each concall and whether it delivered: a credibility record',
  GUIDE: 'Guidance credibility across every company with transcripts',
  MBU: 'Monthly business updates: sales, volumes, disbursements, order book, month by month',
  MBUS: 'Every monthly business update as it is filed, read into figures',
  PEER: 'Industry peers side by side this results season, with verdicts and price moves',
  SEASON: 'Results season: the bar each company must beat, and how stocks moved after each verdict',
  VBAND: 'Where the P/E sits in its own history, with a band chart and re-rating over the year',
  VBANDS: 'Re-rating monitor: companies moving up or down their own valuation range',
  BRK: 'Thesis breakers for this company: the lines that would break your thesis, checked on every filing',
  BRKS: 'Every thesis breaker you have set, and which are broken',
  INS: 'Insider trades: promoters, directors and key staff buying, selling and pledging',
  INSIDER: 'Insider trades across the market, with net promoter and director buying by company',
  ORD: 'Order wins and MoUs filed by the company, each valued and set against annual revenue',
  ORDERS: 'Order wins and MoUs as they are filed, ranked by size against the company’s revenue',
  FUND: 'Fund raising: QIPs, preferential issues, warrants, rights, with dilution',
  FUNDING: 'Fund raising across the market, with dilution and promoter warrants',
  US: 'Indian ADRs overnight and the price they imply in rupees, plus US FDA recalls by Indian drug makers',
  GURU: 'Super-investors: Kacholia, Kedia, Mukul Agrawal, Dolly Khanna and others, their holdings, new stakes, exits and deals',
  VOLX: 'Unusual volume: stocks trading at a multiple of their usual volume, with the likely reason',
  RESDAY: 'Results board meetings today',
  GROW: 'Capex, plant commissioning and acquisitions filed by the company, with amounts against revenue',
  GROWTH: 'Capex and acquisitions across the market: new capacity, commissioning, mergers, with size against revenue',
  MGMT: 'Management and board changes for the company over two years: CEO, CFO, directors, auditors',
  MGMTS: 'Management changes across the market: senior appointments and exits, repeated exits',
  WHY: 'Why it moved: today\'s big movers with the filings and news behind the move',
  IDEAS: 'Idea generator: every company scored on insider buying, orders, results, ownership, guidance and valuation, less red flags',
  PULSE: 'Your names now: day move, distance from 52-week high and low, alerts sent',
  SNAP: 'One-page printable tear sheet for the company, optionally with an AI summary',
  CHAT: 'Ask anything about the company, answered from everything the terminal holds on it, with sources',
  PREP: 'Questions for the next concall, each tied to a specific number, flag or statement',
  CCDIFF: 'What changed between the last two concalls: guidance, new topics, tone',
  RSUM: 'Results summaries: each results PDF read by your local model the moment it is filed, with YoY, QoQ and what stands out',
  RES: 'Results as they are filed: revenue, EBITDA margin, profit and EPS with YoY, straight from NSE XBRL',
  RQ: 'Official quarterly results from NSE filings: 12 quarters with YoY and QoQ',
  TN: 'Thesis note, 6-quarter table, transcripts, stage, 2-4-6-8 weight and review log',
  CC: 'Concall transcripts for the company, searchable',
  CALLS: 'Upcoming concalls and search across every stored transcript',
  RF: 'Your research funnel: coverage, research, portfolio (2-4-6-8) and review log',
  BRIEF: 'Morning brief: results, filings, events, SEBI documents and news on your names',
  GROWW: 'Live prices from your Groww Trade API account, every 5 seconds in market hours',
  TG: 'Phone alerts on Telegram: filings, results, price alerts, new DRHPs, morning brief',
  XL: 'Live links for Excel: watchlist, portfolio, results, financials, filings',
  AI: 'Ask your local Ollama model about any filing, transcript or DRHP (free, private)',
  W: 'Your watchlist with returns, trend and valuation',
  PORT: 'Your portfolio: P&L, weights, sector mix and day change',
  ALRT: 'Price alerts that fire while the terminal is running',
  WS: 'Saved workspaces: window arrangements you can switch between',
  HELP: 'All functions and how the terminal works',
};
const SEC_ORDER = ['DES', 'CHAT', 'SNAP', 'GP', 'FA', 'RQ', 'PEER', 'PREP', 'CCDIFF', 'TN', 'GUID', 'BRK', 'FLAG', 'SHP', 'INS', 'ORD', 'GROW', 'MGMT', 'FUND', 'MBU', 'CC', 'RV', 'VBAND', 'DCF', 'TA', 'SEAG', 'REL', 'CN', 'CACS', 'COMP', 'HP', 'NOTE'];   // the order an analyst works through them
const secFns = sec => Object.values(FN).filter(f => f.sec && !f.hidden && (!sec || sec.type !== 'index' || f.index))
  .sort((a, b) => SEC_ORDER.indexOf(a.code) - SEC_ORDER.indexOf(b.code));

/* ---------- securities ---------- */
const IDXNAME = { N50: 'Nifty 50', NN50: 'Nifty Next 50', MID150: 'Nifty Midcap 150', SML250: 'Nifty Smallcap 250' };
const INDEX = {};
[['NIFTY', 'Nifty 50', '^NSEI'], ['NIFTY 50', 'Nifty 50', '^NSEI'], ['BANKNIFTY', 'Nifty Bank', '^NSEBANK'],
  ['NIFTY BANK', 'Nifty Bank', '^NSEBANK'], ['SENSEX', null, '^BSESN'], ['NIFTY IT', 'Nifty IT', '^CNXIT'],
  ['NIFTY 500', 'Nifty 500', '^CRSLDX'], ['NIFTY NEXT 50', 'Nifty Next 50', '^NSMIDCP'], ['INDIA VIX', 'India VIX', '^INDIAVIX'],
].forEach(([label, name, y]) => { INDEX[label] = { type: 'index', label, name, y }; });
const secLabel = s => (!s ? '' : s.type === 'index' ? `${s.label} Index` : `${s.symbol} IN Equity`);
const secKey = s => (!s ? '' : s.type === 'index' ? 'I:' + s.label : s.symbol);
async function resolveSec(symbol) {
  const info = await http(`/api/security/${enc(symbol.toUpperCase())}`);
  return { type: 'eq', ...info };
}

const recents = () => store.get('recent', []);
function remember(sec) {
  if (!sec || sec.type !== 'eq') return;
  store.set('recent', [{ symbol: sec.symbol, name: sec.name }, ...recents().filter(r => r.symbol !== sec.symbol)].slice(0, 10));
}

/* ---------- windows ---------- */
let wins = [];        // in reading order: column by column, top to bottom
let active = null;
let dragWin = null;

class Win {
  constructor() {
    const el = $('#win').content.firstElementChild.cloneNode(true);
    Object.assign(this, {
      i: 0, el, chip: $('.sec', el), ft: $('.ft', el), fr: $('.fr', el), strip: $('.sb', el),
      tabsEl: $('.tabs', el), body: $('.body', el), sec: null, cur: null, hist: [], token: 0, sort: null,
      st: {}, tabs: [], cleanup: null, timer: null, min: false,
    });
    el.addEventListener('mousedown', () => activate(this));
    el.addEventListener('click', e => this.onClick(e));
    el.addEventListener('keydown', e => {
      const i = e.target.closest('input[data-run]');
      if (i && e.key === 'Enter' && i.value.trim()) this.exec(`${i.dataset.run} ${i.value.trim()}`);
    });
    el.addEventListener('change', e => {
      const s = e.target.closest('select[data-pre]');
      if (s) this.exec(`${s.dataset.pre} ${s.value}`);
    });
    const bar = $('.fb', el);
    bar.addEventListener('dblclick', e => { if (!e.target.closest('button')) toggleMax(this); });
    /* drag the title bar onto another window to move this one */
    bar.draggable = true;
    bar.addEventListener('dragstart', e => { dragWin = this; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', 'win'); });
    bar.addEventListener('dragend', () => { dragWin = null; wins.forEach(w => delete w.el.dataset.drop); });
    el.addEventListener('dragover', e => {
      if (!dragWin || dragWin === this) return;
      e.preventDefault();
      el.dataset.drop = dropZone(el, e);
    });
    el.addEventListener('dragleave', e => { if (!el.contains(e.relatedTarget)) delete el.dataset.drop; });
    el.addEventListener('drop', e => {
      if (!dragWin || dragWin === this) return;
      e.preventDefault();
      moveWin(dragWin, this, dropZone(el, e));
    });
  }

  setTabs(list) { this.tabs = list; }
  setRight(text) { this.fr.textContent = text; }
  refreshEvery(secs) { this.refreshSecs = secs; }
  destroy() { this.token++; clearTimeout(this.timer); if (this.cleanup) this.cleanup(); this.el.remove(); }

  /* Number every pickable item so "3 <GO>" works, Bloomberg-style. */
  finish() {
    this.tabsEl.innerHTML = this.tabs.map(t =>
      `<span class="tab${t.on ? ' on' : ''}" data-k data-cmd="${esc(t.cmd)}">${esc(t.label)}</span>`).join('');
    let k = 0;
    this.el.querySelectorAll('[data-k]').forEach(el => { el.dataset.k = ++k; });
  }

  /* The strip under the title: every function available for the loaded security. */
  renderStrip(f, sec) {
    this.strip.innerHTML = f.sec && sec
      ? secFns(sec).map(x => `<span class="sf${x.code === f.code ? ' on' : ''}" data-cmd="${x.code}" title="${esc(FDESC[x.code] || x.name)}">${x.code}</span>`).join('') +
        `<span class="sfh">functions for ${esc(secLabel(sec))}</span>`
      : '';
  }

  async go(sec, code, args = [], push = true, quiet = false) {
    let f = FN[code];
    if (!f) { code = 'HELP'; f = FN.HELP; args = []; }
    if (f.sec) {
      sec = sec || this.sec;
      if (sec && sec.type === 'index' && !f.index) { code = 'GP'; f = FN.GP; args = []; }
    }
    const sameScreen = this.cur && this.cur.fn === code && (!f.sec || secKey(this.cur.sec) === secKey(sec));
    const same = sameScreen && JSON.stringify(this.cur.args || []) === JSON.stringify((args || []).map(String));
    if (push && this.cur && !same) { this.hist.push(this.cur); if (this.hist.length > 50) this.hist.shift(); }
    if (!sameScreen) this.sort = null;
    if (f.sec && sec) { this.sec = sec; remember(sec); }
    this.cur = { sec: f.sec ? sec : null, fn: code, args };
    const token = ++this.token;
    clearTimeout(this.timer);
    this.refreshSecs = 0;
    this.chip.textContent = secLabel(this.sec);
    this.ft.innerHTML = `<em>${esc(code)}</em>${esc(f.name)}`;
    if (this.min) renderDock();
    if (this === active) Cmd.sync();
    if (!quiet) {
      if (this.cleanup) { this.cleanup(); this.cleanup = null; }
      this.fr.textContent = '';
      this.tabs = [];
      this.renderStrip(f, sec);
      this.finish();
      this.body.className = 'body';
      this.body.innerHTML = '<div class="load">Loading…</div>';
    }
    try {
      if (f.sec && !sec) throw new Error(`${code} runs on a security. Type a company name or symbol in the command line first, e.g. SBIN.`);
      const out = await f.run(this, args.map(String), sec);
      if (token !== this.token) return;
      const top = this.body.scrollTop;
      if (quiet && this.cleanup) { this.cleanup(); this.cleanup = null; }
      this.body.className = 'body';
      if (typeof out === 'function') { this.body.innerHTML = ''; out(this); } else this.body.innerHTML = out;
      if (quiet) this.body.scrollTop = top;
      this.finish();
      if (this.refreshSecs) {
        this.timer = setTimeout(() => {
          if (token === this.token) this.go(this.cur.sec, this.cur.fn, this.cur.args, false, true);
        }, this.refreshSecs * 1000);
      }
    } catch (e) {
      if (token !== this.token) return;
      if (quiet) {      // a background refresh failed: keep the last good view and try again later
        this.timer = setTimeout(() => { if (token === this.token) this.go(this.cur.sec, this.cur.fn, this.cur.args, false, true); }, 60000);
        return;
      }
      this.body.innerHTML = `<div class="err">${esc(e.message)}</div>`;
      this.finish();
    }
    saveLayout();
  }

  /* Parse a command: [security] [function] [arguments]. A bare security opens its function menu. */
  async exec(text) {
    text = text.trim();
    if (!text) return;
    if (/^\d{1,2}$/.test(text)) {
      const el = this.el.querySelector(`[data-k="${+text}"]`);
      if (el) el.click();
      return;
    }
    const tk = text.split(/\s+/), up = tk.map(t => t.toUpperCase());
    if (GLOBAL[up[0]]) return GLOBAL[up[0]](tk.slice(1), this);
    const ix = up.indexOf('INDEX');
    if (ix > 0) {
      const label = up.slice(0, ix).join(' ');
      const sec = INDEX[label] || { type: 'index', label, name: tk.slice(0, ix).join(' '), y: null };
      return this.go(sec, FN[up[ix + 1]] ? up[ix + 1] : 'GP', tk.slice(ix + 2));
    }
    if (FN[up[0]]) return this.go(null, up[0], tk.slice(1));
    const rest = up.slice(1);
    while (rest.length && ['IN', 'EQUITY', 'EQ', '<EQUITY>'].includes(rest[0])) rest.shift();
    const fn = rest.length && FN[rest[0]] ? rest.shift() : null;
    if (rest.length && !fn) return this.understand(text);      // a name or a request in plain words
    let sec;
    try { sec = await resolveSec(up[0]); } catch (e) { return this.understand(text); }
    return this.go(sec, fn || 'MENU', rest);
  }

  /* Plain words ("sbi results", "infy vs tcs", "alert lt above 4000"): ask the server what they mean. */
  async understand(text, depth = 0) {
    let best = null;
    try { best = (await http(`/api/omni?q=${enc(text)}`)).best; } catch (e) { /* fall through */ }
    if (best && best.cmd && depth < 2 && best.cmd.toUpperCase() !== text.toUpperCase()) return this.exec2(best.cmd, depth + 1);
    return this.go(null, 'SECF', [text]);
  }
  exec2(cmd, depth) { this._depth = depth; return this.exec(cmd); }

  /* "< Menu": back to the previous screen; with no history, up to the security's menu, then the function list. */
  back() {
    const h = this.hist.pop();
    if (h) return this.go(h.sec, h.fn, h.args, false);
    const f = this.cur && FN[this.cur.fn];
    if (f && f.sec && this.sec && this.cur.fn !== 'MENU') return this.go(this.sec, 'MENU', [], false);
    if (!this.cur || this.cur.fn !== 'HELP') return this.go(null, 'HELP', [], false);
  }

  onClick(e) {
    if (e.target.closest('a, select, textarea, input')) return;
    const t = e.target;
    const wb = t.closest('[data-w]');
    if (wb) {
      const op = wb.dataset.w;
      if (op === 'min') return minimise(this);
      if (op === 'max') return toggleMax(this);
      if (op === 'close') return closeWin(this);
      if (op === 'csv') return exportCsv(this);
      if (op === 'back') return this.back();
    }
    const sort = t.closest('[data-sort]');
    if (sort && this.cur) {
      const key = sort.dataset.sort;
      this.sort = { key, dir: this.sort && this.sort.key === key ? -this.sort.dir : -1 };
      return this.go(this.cur.sec, this.cur.fn, this.cur.args, false, true);
    }
    const act = t.closest('[data-act]');
    if (act) return ACT[act.dataset.act](this, act);
    const cmd = t.closest('[data-cmd]');
    if (cmd) return this.exec(cmd.dataset.cmd);
    const sym = t.closest('[data-sym]');
    if (sym) return this.exec(`${sym.dataset.sym} DES`);
  }
}

/* Download the main table of a window as CSV, for Excel. */
function exportCsv(w) {
  const table = [...w.body.querySelectorAll('table')].sort((a, b) => b.rows.length - a.rows.length)[0];
  if (!table) { w.setRight('Nothing tabular to export on this screen'); return; }
  const cellText = c => c.innerText.replace(/\s+/g, ' ').trim().replace(/^—$/, '');
  const numeric = s => /^[+-]?[\d,]+(\.\d+)?(%|x| pp| Cr| L)?$/.test(s) ? s.replace(/,/g, '').replace(/( pp|x)$/, '') : s;
  const lines = [...table.rows].map(r => [...r.cells].map(c => {
    const v = numeric(cellText(c));
    return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
  }).join(','));
  const name = `${w.cur.sec ? secKey(w.cur.sec).replace(/[^A-Za-z0-9&-]/g, '') + '_' : ''}${w.cur.fn}${w.cur.args.length ? '_' + w.cur.args.join('-').replace(/[^A-Za-z0-9-]/g, '') : ''}_${TODAY}.csv`;
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  w.setRight(`Exported ${lines.length - 1} rows to ${name}`);
}

/* ---------- layout: columns of windows, every edge draggable ---------- */
const L = { cols: [] };           // [{ w: flexWeight, items: [{ win, h: flexWeight }] }]
let maxWin = null;
let fontSize = 12.5;
const MAX_WINS = 12;

const place = w => { for (const c of L.cols) { const k = c.items.findIndex(it => it.win === w); if (k >= 0) return { col: c, k }; } return null; };

function dropZone(el, e) {
  const r = el.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
  return x < 0.22 ? 'l' : x > 0.78 ? 'r' : y < 0.5 ? 't' : 'b';
}

function gutter(kind, a, b) {
  const g = document.createElement('div');
  g.className = kind;
  g.title = 'Drag to resize · double-click to make equal';
  const key = kind === 'gv' ? 'w' : 'h';
  g.addEventListener('mousedown', e => {
    e.preventDefault();
    const prev = g.previousElementSibling, next = g.nextElementSibling, horiz = kind === 'gv';
    const pa = horiz ? prev.offsetWidth : prev.offsetHeight, pb = horiz ? next.offsetWidth : next.offsetHeight;
    const total = a[key] + b[key], start = horiz ? e.clientX : e.clientY, least = horiz ? 160 : 70;
    document.body.classList.add(horiz ? 'drag-h' : 'drag-v');
    const move = ev => {
      const na = Math.max(least, Math.min(pa + pb - least, pa + (horiz ? ev.clientX : ev.clientY) - start));
      a[key] = total * na / (pa + pb);
      b[key] = total - a[key];
      prev.style.flex = `${a[key]} 1 0`;
      next.style.flex = `${b[key]} 1 0`;
    };
    const up = () => {
      document.body.classList.remove('drag-h', 'drag-v');
      document.removeEventListener('mousemove', move);
      document.removeEventListener('mouseup', up);
      saveLayout();
    };
    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  });
  g.addEventListener('dblclick', () => { a[key] = b[key] = (a[key] + b[key]) / 2; renderLayout(); saveLayout(); });
  return g;
}

function renderLayout() {
  wins = L.cols.flatMap(c => c.items.map(it => it.win));
  wins.forEach((w, i) => { w.i = i; $('.wn', w.el).textContent = i + 1; });
  const shown = w => !w.min && (!maxWin || w === maxWin);
  const grid = $('#grid');
  const keep = new Map(wins.map(w => [w, w.body.scrollTop]));
  grid.replaceChildren();
  const cols = L.cols.map(c => ({ c, items: c.items.filter(it => shown(it.win)) })).filter(x => x.items.length);
  cols.forEach((x, ci) => {
    if (ci) grid.appendChild(gutter('gv', cols[ci - 1].c, x.c));
    const el = document.createElement('div');
    el.className = 'col';
    el.style.flex = `${x.c.w} 1 0`;
    x.items.forEach((it, k) => {
      if (k) el.appendChild(gutter('gh', x.items[k - 1], it));
      it.win.el.style.flex = `${it.h} 1 0`;
      el.appendChild(it.win.el);
    });
    grid.appendChild(el);
  });
  grid.classList.toggle('empty', !cols.length);
  wins.forEach(w => {
    w.body.scrollTop = keep.get(w);
    w.el.classList.toggle('active', w === active);
    const b = $('.wb[data-w="max"]', w.el);
    b.innerHTML = maxWin === w ? '&#x2750;' : '&#x25A1;';
    b.title = maxWin === w ? 'Restore the layout (F11)' : 'Maximise this window (F11)';
  });
  renderDock();
}

function renderDock() {
  const hidden = wins.filter(w => w.min || (maxWin && w !== maxWin));
  const label = w => `<b>${w.i + 1}</b>${w.sec && w.cur && FN[w.cur.fn].sec ? esc(secLabel(w.sec)) + ' · ' : ''}${esc(w.cur ? w.cur.fn : '')}`;
  $('#dock').innerHTML = hidden.length
    ? '<span class="dl">' + (maxWin ? 'Behind:' : 'Minimised:') + '</span>' +
      hidden.map(w => `<span class="dk" data-i="${w.i}" title="Show window ${w.i + 1}">${label(w)}</span>`).join('') +
      '<span class="dk all" data-i="all">Show all</span>'
    : '';
}

function activate(w) {
  if (!w) return;
  const changed = w.min || (maxWin && maxWin !== w);
  if (w.min) w.min = false;
  if (maxWin && maxWin !== w) maxWin = w;      // while maximised, switching window swaps which one fills the screen
  active = w;
  if (changed) renderLayout(); else wins.forEach(x => x.el.classList.toggle('active', x === w));
  Cmd.sync();
}

function minimise(w) {
  if (maxWin === w) maxWin = null;
  w.min = true;
  renderLayout();
  activate(wins.find(x => !x.min) || w);
  saveLayout();
}
function toggleMax(w = active) {
  maxWin = maxWin === w ? null : w;
  if (maxWin) w.min = false;
  active = w;
  renderLayout();
  Cmd.sync();
}
function restoreAll() {
  maxWin = null;
  wins.forEach(w => { w.min = false; });
  renderLayout();
  saveLayout();
}

/* Add a window: into the emptiest column, or a new column once columns are three deep. */
function addWin(state) {
  if (wins.length >= MAX_WINS) return null;
  const w = new Win();
  let col = [...L.cols].sort((a, b) => a.items.length - b.items.length)[0];
  if (!col || (col.items.length >= 3 && L.cols.length < 4)) {
    col = { w: L.cols.length ? L.cols.reduce((s, c) => s + c.w, 0) / L.cols.length : 1, items: [] };
    L.cols.push(col);
  }
  col.items.push({ win: w, h: col.items.length ? col.items.reduce((s, it) => s + it.h, 0) / col.items.length : 1 });
  maxWin = null;
  renderLayout();
  activate(w);
  const s = state || { fn: 'HELP' };
  w.go(s.sec || null, s.fn, s.args || [], false);
  return w;
}

function closeWin(w) {
  if (wins.length <= 1) return;
  const p = place(w);
  p.col.items.splice(p.k, 1);
  if (!p.col.items.length) L.cols.splice(L.cols.indexOf(p.col), 1);
  if (maxWin === w) maxWin = null;
  w.destroy();
  renderLayout();
  if (active === w) activate(wins.find(x => !x.min) || wins[0]);
  saveLayout();
}

/* Move a window next to another: zone l/r makes a new column, t/b stacks in the target's column. */
function moveWin(w, target, zone) {
  const from = place(w);
  const item = from.col.items.splice(from.k, 1)[0];
  if (!from.col.items.length) L.cols.splice(L.cols.indexOf(from.col), 1);
  const to = place(target);
  if (zone === 'l' || zone === 'r') {
    L.cols.splice(L.cols.indexOf(to.col) + (zone === 'r' ? 1 : 0), 0, { w: to.col.w, items: [{ win: w, h: 1 }] });
  } else {
    item.h = to.col.items[to.k].h;
    to.col.items.splice(to.k + (zone === 'b' ? 1 : 0), 0, item);
  }
  renderLayout();
  activate(w);
  saveLayout();
}

/* Rearrange the open windows into a shape: counts of windows per column, e.g. [2, 2]. */
const SHAPES = { '1': [1], '2': [1, 1], '3': [1, 1, 1], '2X2': [2, 2], '3X2': [2, 2, 2], '1+2': [1, 2], '2+1': [2, 1], '1+3': [1, 3], '4X2': [2, 2, 2, 2] };
function applyShape(shape) {
  const need = shape.reduce((s, n) => s + n, 0);
  const list = [...wins];
  while (list.length < need && list.length < MAX_WINS) { const w = new Win(); w.pending = { fn: 'HELP' }; list.push(w); }
  L.cols = shape.map(() => ({ w: 1, items: [] }));
  let c = 0;
  list.forEach(w => {
    while (c < shape.length && L.cols[c].items.length >= shape[c]) c++;
    // windows beyond the shape's count go to whichever column is shortest
    const col = c < shape.length ? L.cols[c] : [...L.cols].sort((x, y) => x.items.length - y.items.length)[0];
    col.items.push({ win: w, h: 1 });
    w.min = false;
  });
  if (shape.length === 2 && shape[0] === 1 && shape[1] > 1) L.cols[0].w = 1.4;     // the single window is the main one
  maxWin = null;
  renderLayout();
  list.forEach(w => { if (w.pending) { const s = w.pending; delete w.pending; w.go(s.sec || null, s.fn, s.args || [], false); } });
  activate(active && wins.includes(active) ? active : wins[0]);
  saveLayout();
}
function equalise() {
  L.cols.forEach(c => { c.w = 1; c.items.forEach(it => { it.h = 1; }); });
  renderLayout();
  saveLayout();
}

function setFont(px) {
  fontSize = Math.max(9.5, Math.min(20, +px || 12.5));
  document.documentElement.style.setProperty('--fs', fontSize + 'px');
  store.set('font', fontSize);
}

/* ---------- workspaces: a whole arrangement, saved by name ---------- */
const snapshot = () => ({
  cols: L.cols.map(c => ({ w: c.w, items: c.items.map(it => ({
    h: it.h, min: it.win.min, sec: it.win.sec, fn: it.win.cur ? it.win.cur.fn : 'HELP', args: it.win.cur ? it.win.cur.args : [] })) })),
});
function restore(snap) {
  wins.forEach(w => w.destroy());
  maxWin = null;
  L.cols = snap.cols.filter(c => c.items && c.items.length).map(c => ({
    w: c.w || 1,
    items: c.items.map(it => { const w = new Win(); w.min = !!it.min; w.pending = it; return { win: w, h: it.h || 1 }; }),
  }));
  renderLayout();
  active = null;
  activate(wins.find(w => !w.min) || wins[0]);
  wins.forEach(w => { const s = w.pending; delete w.pending; w.sec = s.sec || null; w.go(FN[s.fn] && FN[s.fn].sec ? s.sec : null, FN[s.fn] ? s.fn : 'HELP', s.args || [], false); });
}
let saveTimer = null;
function saveLayout() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => store.set('layout6', snapshot()), 150);
}
const grid4 = (...fns) => ({ cols: [0, 1].map(c => ({ w: 1, items: [0, 1].map(r => ({ h: 1, ...fns[c * 2 + r] })) })) });
const BUILTIN = {
  MORNING: () => ({ cols: [
    { w: 1, items: [{ h: 1, fn: 'WEI' }, { h: 1, fn: 'CF' }] },
    { w: 1, items: [{ h: 1, fn: 'W' }, { h: 1, fn: 'N' }] },
    { w: 0.8, items: [{ h: 1, fn: 'N', args: ['SOC'] }] },     // RedBox India and Walter Bloomberg, live
    { w: 0.9, items: [{ h: 1, fn: 'RSUM' }] },                 // results summaries as they are filed
  ] }),
  SCREENING: () => ({ cols: [{ w: 1.5, items: [{ h: 1.3, fn: 'EQS' }, { h: 1, fn: 'IMAP' }] }, { w: 1, items: [{ h: 1, fn: 'MOST' }, { h: 1, fn: 'W' }] }] }),
  /* Results day: summaries as they land, official figures, the live filing stream and the news reaction. */
  RESULTS: () => ({ cols: [
    { w: 1.3, items: [{ h: 1, fn: 'RSUM' }] },
    { w: 1.2, items: [{ h: 1.2, fn: 'RES' }, { h: 1, fn: 'SEASON', args: ['REACT'] }] },
    { w: 1, items: [{ h: 1, fn: 'ORDERS' }, { h: 1, fn: 'CF' }, { h: 1, fn: 'FLAGS', args: ['HIGH'] }] },
  ] }),
  /* One company, read the way you would before taking a view: results, peers, what management promised,
     who owns it, red flags, valuation range and the concall library. Uses the security loaded in the active
     window, else the last one you looked at. */
  RESEARCH: () => {
    const sec = (active && active.sec && active.sec.type === 'eq') ? active.sec
      : (recents()[0] ? { type: 'eq', ...recents()[0] } : { type: 'eq', symbol: 'SBIN', name: 'State Bank of India' });
    const s = (fn, args = [], h = 1) => ({ h, sec, fn, args });
    return { cols: [
      { w: 1.2, items: [s('RQ', [], 1.2), s('PEER')] },
      { w: 1.1, items: [s('GUID'), s('SHP')] },
      { w: 1, items: [s('CHAT'), s('VBAND'), s('FLAG')] },
    ] };
  },
  /* Governance and ownership risk across the market and your names: red flags, pledges, deals, breakers. */
  RISK: () => ({ cols: [
    { w: 1.3, items: [{ h: 1, fn: 'FLAGS', args: ['MINE'] }, { h: 1, fn: 'FLAGS', args: ['HIGH'] }] },
    { w: 1.2, items: [{ h: 1, fn: 'OWN', args: ['MOVES'] }, { h: 1, fn: 'OWN', args: ['PLEDGE'] }] },
    { w: 1, items: [{ h: 1, fn: 'INSIDER' }, { h: 1, fn: 'FUNDING', args: ['PROMOTER'] }, { h: 1, fn: 'BRKS' }] },
  ] }),
  /* Management: the concall calendar and transcripts, guidance credibility, monthly updates, and the AI reader. */
  CALLS: () => ({ cols: [
    { w: 1.1, items: [{ h: 1, fn: 'CALLS' }, { h: 1, fn: 'GUIDE' }] },
    { w: 1.1, items: [{ h: 1, fn: 'MBUS' }, { h: 1, fn: 'EVTS', args: ['RES'] }] },
    { w: 1.2, items: [{ h: 1, fn: 'AI' }] },
  ] }),
  /* Portfolio review (2-4-6-8): positions, the funnel, thesis breakers, valuation re-rating and the watchlist. */
  REVIEW: () => ({ cols: [
    { w: 1.2, items: [{ h: 1.1, fn: 'PORT' }, { h: 1, fn: 'IDEAS' }] },
    { w: 1.1, items: [{ h: 1, fn: 'BRKS' }, { h: 1, fn: 'VBANDS' }] },
    { w: 1, items: [{ h: 1, fn: 'W' }, { h: 1, fn: 'FLAGS', args: ['MINE'] }] },
  ] }),
};
const wsNames = () => store.keys('ws:').map(k => k.slice(3)).sort();
function wsSave(name) { store.set('ws:' + name.toUpperCase(), snapshot()); }
function wsLoad(name) {
  name = name.toUpperCase();
  const snap = store.get('ws:' + name, null) || (BUILTIN[name] && BUILTIN[name]());
  if (!snap) return false;
  store.set('ws:~PREVIOUS', snapshot());
  restore(snap);
  saveLayout();
  return true;
}
/* Deep dive: one company across six windows, the way you would lay out a first read. */
function deepDive(sec) {
  store.set('ws:~PREVIOUS', snapshot());
  const s = (fn, args = [], h = 1) => ({ h, sec, fn, args });
  restore({ cols: [
    { w: 1.05, items: [s('DES', [], 1.25), s('CN')] },
    { w: 1.15, items: [s('FA', ['IS', 'VAL'], 1.25), s('RV')] },
    { w: 1, items: [s('GP', ['1Y']), s('FA', ['Q', 'VAL'])] },
  ] });
  saveLayout();
}

/* Commands that act on the terminal itself, not on one window. */
const GLOBAL = {
  LAYOUT(a) { const k = (a[0] || '').toUpperCase(); if (k === 'EQUAL') equalise(); else if (SHAPES[k]) applyShape(SHAPES[k]); else active.go(null, 'WS', []); },
  FONT(a) { const v = (a[0] || '').toUpperCase(); setFont(v === '+' ? fontSize + 1 : v === '-' ? fontSize - 1 : v || 12.5); },
  WIN(a, w) { const k = (a[0] || 'NEW').toUpperCase(); if (k === 'CLOSE') closeWin(w); else addWin(); },
  async DD(a, w) {
    let sec = w.sec;
    if (a[0]) { try { sec = await resolveSec(a[0]); } catch (e) { return w.go(null, 'SECF', [a.join(' ')]); } }
    if (!sec || sec.type !== 'eq') return w.go(null, 'WS', []);
    deepDive(sec);
  },
  WS(a, w) {
    const op = (a[0] || '').toUpperCase(), name = a.slice(1).join(' ').toUpperCase();
    if (op === 'SAVE' && name) wsSave(name);
    else if (op === 'DEL' && name) store.del('ws:' + name);
    else if (op === 'BACK') return wsLoad('~PREVIOUS');
    else if (op === 'LOAD' && name) { if (wsLoad(name)) return; } else if (op && wsLoad(a.join(' '))) return;
    (wins.includes(w) ? w : active).go(null, 'WS', []);
  },
};
const GDESC = {
  DD: ['Deep dive', 'One company across six windows: description, financials, peers, chart, quarterly, news. DD SBIN'],
  LAYOUT: ['Window layout', 'LAYOUT 2X2 · 3X2 · 1+2 · 3 · EQUAL — or drag the borders and title bars'],
  WIN: ['Windows', 'WIN NEW adds a window, WIN CLOSE closes the highlighted one'],
  FONT: ['Text size', 'FONT 14, FONT +, FONT -'],
};

/* ---------- the command line (one, at the top; it drives the highlighted window) ---------- */
const Cmd = {
  items: [], sel: -1, token: 0, hist: [], hpos: 0, timer: null,

  init() {
    this.input = $('#ci'); this.ac = $('#ac');
    this.input.addEventListener('input', () => { clearTimeout(this.timer); this.timer = setTimeout(() => this.suggest(), 110); });
    this.input.addEventListener('focus', () => this.suggest());
    this.input.addEventListener('blur', () => setTimeout(() => this.close(), 160));
    this.input.addEventListener('keydown', e => this.onKey(e));
    $('#go').addEventListener('click', () => this.submit());
    $('#tsec').addEventListener('click', () => { if (active.sec) active.go(active.sec, 'MENU', []); });
  },

  /* Show which window and which loaded security a command will apply to. */
  sync() {
    if (!active) return;
    $('#tw').textContent = active.i + 1;
    $('#tsec').textContent = secLabel(active.sec);
  },

  open() { return this.ac.classList.contains('open'); },
  close() { this.ac.classList.remove('open'); this.items = []; this.sel = -1; },

  run(cmd) {
    clearTimeout(this.timer);
    this.token++;
    this.input.value = '';
    this.close();
    if (!cmd.trim()) return;
    if (this.hist[this.hist.length - 1] !== cmd) this.hist.push(cmd);
    this.hpos = this.hist.length;
    if (!cmd.startsWith('url:')) store.set('cmdhist', [cmd, ...store.get('cmdhist', []).filter(c => c !== cmd)].slice(0, 30));
    active.exec(cmd);
  },
  submit() { this.run(this.input.value); },

  onKey(e) {
    const open = this.open() && this.items.length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const d = e.key === 'ArrowDown' ? 1 : -1;
      if (open && (this.input.value.trim() || this.sel >= 0 || d > 0)) this.move(d);
      else if (this.hist.length) {       // command history
        this.hpos = Math.max(0, Math.min(this.hist.length, this.hpos + d));
        this.input.value = this.hist[this.hpos] || '';
      }
      e.preventDefault();
    } else if (e.key === 'Enter') {
      if (open && this.sel >= 0) this.pick(this.items[this.sel]);
      else this.run(this.input.value);
    } else if (e.key === 'Tab' && open) {
      this.input.value = (this.items[Math.max(0, this.sel)].fill || this.input.value.trim()) + ' ';
      this.suggest();
      e.preventDefault();
    } else if (e.key === 'PageDown' || e.key === 'PageUp') {
      active.body.scrollBy(0, (e.key === 'PageDown' ? 1 : -1) * active.body.clientHeight * 0.9);
      e.preventDefault();
    }
  },

  move(d) {
    this.sel = (this.sel + d + this.items.length) % this.items.length;
    this.ac.querySelectorAll('.it').forEach((el, i) => {
      el.classList.toggle('sel', i === this.sel);
      if (i === this.sel) el.scrollIntoView({ block: 'nearest' });
    });
  },

  render(sections, keepSel) {
    sections = sections.filter(s => s.items.length);
    const prev = keepSel && this.sel >= 0 && this.items[this.sel] ? this.items[this.sel].cmd : null;
    this.items = sections.flatMap(s => s.items);
    if (!this.items.length) return this.close();
    let i = 0;
    const px = it => (isNum(it.last) ? `<em>${N(it.last, it.last < 100 ? 2 : 1)} <u class="${it.chg > 0 ? 'up' : it.chg < 0 ? 'dn' : ''}">${isNum(it.chg) ? (it.chg > 0 ? '+' : '') + it.chg.toFixed(2) + '%' : ''}</u></em>` : '');
    this.ac.innerHTML = sections.map(s => `<h6>${esc(s.title)}</h6>` + s.items.map(it =>
      `<div class="it${it.best ? ' best' : ''}" data-i="${i++}"><b>${it.star ? '<s>★</s>' : ''}${esc(it.left)}</b><span>${esc(it.right)}</span>${it.dim ? `<i>${esc(it.dim)}</i>` : ''}${px(it)}</div>`).join('')).join('') +
      '<div class="ach">Enter run · Tab complete · ↑↓ choose · Esc close · Ctrl+K or / from anywhere · try “sbi results”, “infy vs tcs”, “alert lt above 4000”, “pe&lt;20 roe&gt;18”, “buyback”</div>';
    this.ac.querySelectorAll('.it').forEach(el => el.addEventListener('mousedown', ev => {
      ev.preventDefault();
      this.pick(this.items[+el.dataset.i]);
    }));
    this.sel = prev ? this.items.findIndex(it => it.cmd === prev) : -1;
    if (this.sel >= 0) this.ac.querySelectorAll('.it')[this.sel].classList.add('sel');
    this.ac.classList.add('open');
  },

  /* Run a chosen row: a command, or a document that opens in a new tab. */
  pick(it) {
    if (it.url) { window.open(it.url, '_blank', 'noopener'); this.input.value = ''; this.close(); return; }
    this.run(it.cmd);
  },

  async suggest() {
    const raw = this.input.value, q = raw.trim(), token = ++this.token;
    if (document.activeElement !== this.input) return this.close();
    this.best = null;
    const fnItem = (f, cmd, note) => ({ left: f.code, right: f.name, dim: note || FDESC[f.code], cmd, fill: cmd });
    const secItem = s => ({ left: `${s.symbol} IN Equity`, right: s.name, dim: [s.idx ? IDXNAME[s.idx] || s.idx : '', s.industry || ''].filter(Boolean).join(' · '),
      cmd: s.symbol, fill: s.symbol, last: s.last, chg: s.chg, star: s.watch });
    const gItem = k => ({ left: k, right: GDESC[k][0], dim: GDESC[k][1], cmd: k, fill: k });
    const market = Object.values(FN).filter(f => !f.sec && !f.hidden);
    const sections = [];

    if (!q) {      // nothing typed: what can I do from here?
      if (active.sec) sections.push({ title: `FUNCTIONS FOR ${secLabel(active.sec).toUpperCase()}`, items: secFns(active.sec).map(f => fnItem(f, f.code)) });
      sections.push({ title: 'RECENT SECURITIES', items: recents().filter(r => !active.sec || r.symbol !== active.sec.symbol).slice(0, 6).map(secItem) });
      sections.push({ title: 'RECENT COMMANDS', items: [...new Set(store.get('cmdhist', []))].slice(0, 6).map(c => ({ left: c.split(' ')[0], right: c, dim: 'run again', cmd: c, fill: c })) });
      sections.push({ title: 'MARKET FUNCTIONS', items: market.map(f => fnItem(f, f.code)) });
      sections.push({ title: 'TERMINAL', items: Object.keys(GDESC).map(gItem) });
      return this.render(sections);
    }
    if (/^\d+$/.test(q)) return this.close();
    const toks = q.toUpperCase().split(/\s+/), first = toks[0];
    if ((FN[first] || GLOBAL[first]) && toks.length > 1) return this.close();          // typing a function's arguments
    const o = await http(`/api/omni?q=${enc(q)}`).catch(() => ({ best: null, securities: [] }));
    if (token !== this.token) return;
    const secs = o.securities || [];

    /* functions by code, name or what they do ("dividend" finds CACS, "peers" finds RV) */
    const words = q.toLowerCase().split(/\s+/).filter(w => w.length > 2);
    const match = s => Object.values(FN).filter(f => !f.hidden && (f.code.startsWith(s) || f.name.toUpperCase().includes(s)
      || (toks.length === 1 && s.length > 3 && (FDESC[f.code] || '').toUpperCase().includes(s))))
      .sort((x, y) => y.code.startsWith(s) - x.code.startsWith(s) || (y.name.toUpperCase().includes(s) - x.name.toUpperCase().includes(s)) || x.code.localeCompare(y.code));
    const exact = secs.find(x => x.symbol === first);
    const part = toks.length === 2 ? toks[1] : '';
    const strict = !!(FN[first] || GLOBAL[first] || (exact && (toks.length === 1 || FN[toks[1]])));
    const fnSection = toks.length === 1 ? {
      title: 'FUNCTIONS',
      items: [...match(first).filter(f => !f.sec || active.sec).slice(0, 7).map(f => fnItem(f, f.code, f.sec ? `on ${secLabel(active.sec)}` : null)),
        ...Object.keys(GDESC).filter(k => k.startsWith(first)).map(gItem)],
    } : null;

    /* what the words most likely mean, in one row: Enter runs it */
    if (o.best && !strict && !(o.best.cmd === first && exact)) {
      this.best = o.best.cmd;
      sections.push({ title: o.best.weak ? 'SEARCH' : 'BEST MATCH — PRESS ENTER', items: [{ left: o.best.cmd.length > 22 ? o.best.cmd.slice(0, 21) + '…' : o.best.cmd, right: o.best.label, dim: '', cmd: o.best.cmd, fill: o.best.cmd, best: true,
        last: o.best.sec && o.best.sec.last, chg: o.best.sec && o.best.sec.chg }] });
    }

    /* A symbol was typed in full, or the words name one company: list what you can do with it. */
    const co = exact || (o.best && o.best.sec && !o.best.weak ? secs.find(x => x.symbol === o.best.sec.symbol) : null);
    let secSection = null;
    if (co && (exact ? toks.length <= 2 : true)) {
      const fns = secFns().filter(f => !exact || !part || f.code.startsWith(part) || f.name.toUpperCase().includes(part));
      if (fns.length) {
        secSection = { title: `${co.symbol} IN EQUITY · ${co.name.toUpperCase()}${isNum(co.last) ? ` · ${N(co.last, 1)} ${isNum(co.chg) ? (co.chg > 0 ? '+' : '') + co.chg.toFixed(2) + '%' : ''}` : ''} — FUNCTIONS`, items: [
          ...(exact && part ? [] : [{ left: co.symbol, right: 'Open this security’s function menu', dim: co.industry, cmd: co.symbol, fill: co.symbol, star: co.watch },
            { left: 'DD', right: 'Deep dive', dim: 'Lay this company out across six windows', cmd: `DD ${co.symbol}`, fill: `DD ${co.symbol}` },
            ...(co.watch ? [] : [{ left: 'W ADD', right: 'Add to your watchlist', dim: 'filings, results and alerts then follow it', cmd: `W ADD ${co.symbol}`, fill: `W ADD ${co.symbol}` }])]),
          ...fns.slice(0, exact ? 99 : 8).map(f => fnItem(f, `${co.symbol} ${f.code}`)),
        ] };
      }
    }
    const fnFirst = FN[first] || GLOBAL[first];
    if (fnFirst && fnSection) sections.push(fnSection);
    if (secSection) sections.push(secSection);
    if (!fnFirst && fnSection) sections.push(fnSection);
    sections.push({ title: co ? 'OTHER SECURITIES' : 'SECURITIES', items: secs.filter(x => x !== co).slice(0, co ? 5 : 8).map(secItem) });
    this.render(sections);

    /* documents arrive a moment later: filings, news, offer documents, transcripts */
    if (q.length < 3 || strict && !exact) return;
    const d = await http(`/api/omni/docs?q=${enc(q)}`).catch(() => null);
    if (!d || token !== this.token || document.activeElement !== this.input) return;
    const when = t => (typeof t === 'number' ? new Date(t * 1000).toLocaleString('en-IN', { hour12: false, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : String(t || '').slice(5, 16));
    const clean = t => String(t || '').replace(/^BSE \d+ \| /, '').replace(/^.*?has informed the Exchange (about|regarding)\s*/i, '').replace(/\s*\|\s*/g, ' - ');
    const more = (label, cmd) => ({ left: '…', right: label, dim: '', cmd, fill: cmd });
    const docSections = [
      { title: d.symbol ? `LATEST FILINGS · ${d.symbol}` : 'FILINGS MENTIONING THIS', items: [
        ...d.filings.map(f => ({ left: d.symbol ? when(f.published) : (f.symbol || short(f.company, 16)), right: short(clean(f.summary), 70), dim: d.symbol ? 'opens the PDF' : when(f.published), url: f.link, cmd: 'url:' + f.link, fill: q })),
        ...(d.filings.length ? [more(d.symbol ? 'All filings and news for this company' : 'Search every filing since 2020', d.symbol ? `${d.symbol} CN` : `FS ${q}`)] : [])] },
      { title: 'NEWS', items: [
        ...d.news.map(n => ({ left: short(n.source, 16), right: short(n.title, 78), dim: when(n.ts), url: n.link, cmd: 'url:' + n.link, fill: q })),
        ...(d.news.length && !d.symbol ? [more('All headlines on the wire', `N ${q}`)] : [])] },
      { title: 'SEBI OFFER DOCUMENTS', items: d.offers.map(x => ({ left: x.doc_type, right: x.company, dim: x.date, cmd: `IPO FIND ${x.company}`, fill: q })) },
      { title: 'CONCALL TRANSCRIPTS', items: d.calls.map(c => ({ left: c.symbol, right: c.snippet ? short(c.snippet, 78) : `Transcript of ${when(c.published)}`, dim: c.snippet ? when(c.published) : 'ask AI about it',
        cmd: c.snippet ? `CALLS FIND ${q}` : `AI SRC cc:${c.link}`, fill: q })) },
    ];
    this.render([...sections, ...docSections], true);
  },
};

/* The bar from anywhere: Ctrl+K, or "/" when not typing in a field. Esc leaves it. */
document.addEventListener('keydown', e => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || '') || (document.activeElement || {}).isContentEditable;
  if ((e.ctrlKey && e.key.toLowerCase() === 'k') || (e.key === '/' && !typing)) {
    e.preventDefault();
    Cmd.input.focus();
    Cmd.input.select();
  } else if (e.key === 'Escape' && document.activeElement === Cmd.input) {
    if (Cmd.open()) Cmd.close(); else Cmd.input.blur();
  }
}, true);

/* Actions for buttons that are not commands. */
const ACT = {
  async wladd(w, el) {
    const syms = await http('/api/watchlist');
    await http('/api/watchlist', jsonOpts('PUT', [...syms, el.dataset.s]));
    el.textContent = `${el.dataset.s} is in your watchlist`;
    wins.filter(x => x.cur && x.cur.fn === 'W').forEach(x => x.go(null, 'W', [], false, true));
  },
  async wldel(w, el) {
    const syms = await http('/api/watchlist');
    await http('/api/watchlist', jsonOpts('PUT', syms.filter(s => s !== el.dataset.s)));
    w.go(null, 'W', [], false, true);
  },
};

/* ---------- global chrome: cues, clock, layout menu, alerts ---------- */
async function refreshCues() {
  try {
    const d = await http('/api/cues');
    $('#cuelist').innerHTML = d.cues.map((c, i) =>
      `<div class="cue" data-i="${i}"><b>${esc(c.label)}</b><span>${N(c.last)}</span>${P(c.chg)}</div>`).join('');
    $('#cuelist').onclick = e => {
      const el = e.target.closest('.cue');
      if (!el) return;
      const c = d.cues[+el.dataset.i];
      active.go(INDEX[c.label] || { type: 'index', label: c.label, name: null, y: c.ticker }, 'GP', []);
    };
    window.marketOpen = d.market_open;
  } catch (e) { /* keep last strip */ }
}
function tick() {
  const t = new Date().toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata', hour12: false });
  $('#clock').innerHTML = `<i class="${window.marketOpen ? 'open' : ''}">${window.marketOpen ? 'NSE OPEN' : 'NSE CLOSED'}</i>${t} IST`;
}

function flash(html, cmd) {
  $('#alertmsg').innerHTML = html;
  $('#alertmsg').dataset.cmd = cmd;
  $('#alert').classList.add('flash');
  setTimeout(() => $('#alert').classList.remove('flash'), 10000);
}
let lastFiling = null;
async function refreshAlert() {
  try {
    const d = await http('/api/filings?watch=true&limit=1');
    const it = d.items[0];
    if (it) {
      const id = it.published + it.company + it.summary;
      const html = `<b>WATCHLIST FILING</b>${esc(it.published.slice(5, 16))} · ${esc(it.symbol || it.company)} · ${esc(d.feeds[it.feed])} · ${esc(it.summary.replace(/\s*\|\s*/g, ' · ').slice(0, 160))}`;
      if (lastFiling && lastFiling !== id) flash(html, 'CF WATCH');
      else if (!lastFiling) { $('#alertmsg').innerHTML = html; $('#alertmsg').dataset.cmd = 'CF WATCH'; }
      lastFiling = id;
    }
  } catch (e) { /* ignore */ }
  try {
    const alerts = await http('/api/alerts');
    const seen = store.get('alertSeen', 0);
    const fresh = alerts.filter(a => a.hit_ts && a.hit_ts > seen);
    if (fresh.length) {
      store.set('alertSeen', Math.max(...fresh.map(a => a.hit_ts)));
      const a = fresh[0], text = `${a.symbol} ${a.op === '>' ? 'rose above' : 'fell below'} ${N(a.level)} — now ${N(a.hit_px)}`;
      flash(`<b>PRICE ALERT</b>${esc(text.replace(/<[^>]+>/g, ''))}`, 'ALRT');
      if (window.Notification && Notification.permission === 'granted') new Notification('India Terminal — price alert', { body: text.replace(/<[^>]+>/g, '') });
    }
  } catch (e) { /* ignore */ }
}

/* New filings are pushed from the server; refresh the screens that show them straight away. */
function listenForFilings() {
  if (!window.EventSource) return;
  const es = new EventSource('/api/stream');
  let pending = null;
  es.addEventListener('filing', () => {
    clearTimeout(pending);            // several filings in the same instant: one refresh
    pending = setTimeout(() => {
      wins.filter(w => w.cur && w.cur.fn === 'CF').forEach(w => w.go(null, 'CF', w.cur.args, false, true));
      refreshAlert();
    }, 60);
  });
}

/* Flash when SEBI publishes a new draft offer document. */
async function refreshOffers() {
  try {
    const d = await http('/api/drhp?kind=DRHP&limit=5');
    const seen = store.get('drhpSeen', 0);
    const fresh = d.items.filter(i => !i.backlog && i.first_seen > seen);
    if (fresh.length) {
      store.set('drhpSeen', Math.max(...fresh.map(i => i.first_seen)));
      const it = fresh[0];
      flash(`<b>NEW ON SEBI</b>${esc(it.company)} · ${esc(it.doc_type)}`, `IPO DOC ${it.id}`);
      if (window.Notification && Notification.permission === 'granted') new Notification('India Terminal — new offer document', { body: `${it.company} · ${it.doc_type}` });
    }
  } catch (e) { /* ignore */ }
}

function toggleMenu(show) {
  const m = $('#lm');
  if (show === false || m.classList.contains('open')) { m.classList.remove('open'); return; }
  const item = (label, cmd, note = '') => `<div class="mi" data-cmd="${esc(cmd)}"><span>${esc(label)}</span><i>${esc(note)}</i></div>`;
  m.innerHTML = '<h6>WINDOWS</h6>' + item('Add a window', 'WIN NEW', `${wins.length} open, up to ${MAX_WINS}`) + item('Make all windows equal size', 'LAYOUT EQUAL') +
    '<h6>ARRANGE</h6>' + [['1', 'One window'], ['2', 'Two side by side'], ['3', 'Three columns'], ['2X2', 'Two by two'], ['1+2', 'One large, two stacked'],
      ['1+3', 'One large, three stacked'], ['3X2', 'Six: three columns of two'], ['4X2', 'Eight: four columns of two']].map(([k, l]) => item(l, `LAYOUT ${k}`, k)).join('') +
    '<h6>WORKSPACES</h6>' + item('Morning monitor', 'WS LOAD MORNING', 'indices · watchlist · filings · news') + item('Screening desk', 'WS LOAD SCREENING', 'screener · sector map · movers') +
    item('Results day', 'WS LOAD RESULTS', 'summaries · official figures · reactions · live filings · red flags') +
    item(`Company research${active && active.sec && active.sec.type === 'eq' ? ': ' + active.sec.symbol : ''}`, 'WS LOAD RESEARCH', 'results · peers · guidance · ownership · valuation · flags · concalls') +
    item('Governance & ownership risk', 'WS LOAD RISK', 'red flags · shareholding moves · pledges · deals · breakers') +
    item('Management & concalls', 'WS LOAD CALLS', 'concalls · guidance credibility · monthly updates · AI reader') +
    item('Portfolio review (2-4-6-8)', 'WS LOAD REVIEW', 'portfolio · funnel · breakers · re-rating · watchlist') +
    (active.sec && active.sec.type === 'eq' ? item(`Deep dive on ${active.sec.symbol}`, `DD ${active.sec.symbol}`, 'six windows on one company') : '') +
    wsNames().filter(n => !n.startsWith('~')).map(n => item(n, `WS LOAD ${n}`, 'saved')).join('') +
    item('Back to the previous arrangement', 'WS BACK') + item('Save or manage workspaces…', 'WS') +
    '<h6>TEXT SIZE</h6>' + item('Larger', 'FONT +', `${fontSize}px`) + item('Smaller', 'FONT -') + item('Default', 'FONT 12.5');
  m.classList.add('open');
}

/* pick up new screens without a manual refresh: when the terminal's code changes on disk, reload once you are not typing
   (the layout is saved, so every window comes back as it was) */
let webVersion = null;
async function checkVersion() {
  try {
    const v = (await http('/api/version')).v;
    if (webVersion === null) { webVersion = v; return; }
    if (v === webVersion) return;
    const el = document.activeElement;
    const typing = el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable) && (el.value || '').length;
    if (!typing) { saveLayout(); setTimeout(() => location.reload(), 300); }
  } catch (e) { /* server restarting: try again next time */ }
}

function boot() {
  Cmd.init();
  checkVersion();
  setInterval(checkVersion, 30000);
  setFont(store.get('font', 12.5));
  const saved = store.get('layout6', null);
  // once: give an existing layout the results-summary column on the right
  if (saved && saved.cols && saved.cols.length && !store.get('rsum-added', false) && !saved.cols.some(c => c.items.some(it => it.fn === 'RSUM'))) {
    saved.cols.push({ w: 0.9, items: [{ h: 1, fn: 'RSUM', args: [] }] });
  }
  store.set('rsum-added', true);
  restore(saved && saved.cols && saved.cols.length ? saved : BUILTIN.MORNING());

  $('#alertmsg').addEventListener('click', e => active.exec(e.currentTarget.dataset.cmd || 'CF WATCH'));
  $('#dock').addEventListener('click', e => {
    const el = e.target.closest('.dk');
    if (!el) return;
    if (el.dataset.i === 'all') return restoreAll();
    activate(wins[+el.dataset.i]);
    saveLayout();
  });
  $('#tb').addEventListener('click', e => {
    const b = e.target.closest('[data-t]');
    if (!b) return;
    if (b.dataset.t === 'add') addWin();
    else if (b.dataset.t === 'menu') toggleMenu();
    else GLOBAL.FONT([b.dataset.t === 'big' ? '+' : '-']);
  });
  $('#lm').addEventListener('click', e => {
    const it = e.target.closest('.mi');
    if (!it) return;
    toggleMenu(false);
    active.exec(it.dataset.cmd);
  });
  document.addEventListener('mousedown', e => { if (!e.target.closest('#lm, #tb')) toggleMenu(false); });

  document.addEventListener('keydown', e => {
    if (e.altKey && e.key >= '1' && e.key <= '9') { const w = wins[+e.key - 1]; if (w) { activate(w); Cmd.input.focus(); } e.preventDefault(); return; }
    if (e.key === 'F11') { toggleMax(); e.preventDefault(); return; }
    if (e.altKey && e.key.toLowerCase() === 'm') { minimise(active); e.preventDefault(); return; }
    if (e.altKey && e.key.toLowerCase() === 'n') { addWin(); e.preventDefault(); return; }
    if (e.altKey && e.key.toLowerCase() === 'w') { closeWin(active); e.preventDefault(); return; }
    const el = document.activeElement, tag = el && el.tagName;
    if (e.key === 'Escape') {
      toggleMenu(false);
      if (tag === 'TEXTAREA' || (tag === 'INPUT' && el !== Cmd.input)) { el.blur(); return; }
      if (Cmd.input.value) { Cmd.input.value = ''; Cmd.suggest(); return; }
      if (Cmd.open()) return Cmd.close();
      return active.back();
    }
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) Cmd.input.focus();
  });
  refreshCues(); setInterval(refreshCues, 60000);
  tick(); setInterval(tick, 1000);
  refreshAlert(); setInterval(refreshAlert, 5000);
  refreshOffers(); setInterval(refreshOffers, 20000);
  listenForFilings();
}
