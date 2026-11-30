/* MICH Sim interactive mock. Vanilla JS so it opens from file://. State comes from the URL hash:
   #view=results  #theme=dark|light  #state=empty|weights|full|badlink|loading|ratelimit|timeout|offline|noresult
   #search=<query>  #options=1  #custom=1  #scrub=0.62 (freeze the chart cursor for screenshots)  */
(function () {
  const M = window.MOCK, I = n => `<span class="i">${window.ICONS[n]}</span>`, I16 = n => `<span class="i i-16">${window.ICONS[n]}</span>`, I24 = n => `<span class="i i-24">${window.ICONS[n]}</span>`;
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const fd = d => { const [y, m, dd] = d.split('-'); return `${+dd} ${MONTHS[m - 1]} ${y}`; };
  const fdShort = d => { const [y, m] = d.split('-'); return `${MONTHS[m - 1]} ${y}`; };
  const MINUS = '\u2212';
  const sgn = x => (x < 0 ? MINUS : '+');
  const pct = (x, dp = 1) => x == null ? '—' : sgn(x) + Math.abs(x * 100).toFixed(dp) + '%';
  const pctU = (x, dp = 1) => (x < 0 ? MINUS : '') + Math.abs(x * 100).toFixed(dp) + '%';
  const usd = x => (x < 0 ? MINUS : '') + '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const pp = x => sgn(x) + Math.abs(x * 100).toFixed(1) + ' pp';
  const cls = x => x < 0 ? 'neg' : 'pos';
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

  const H = Object.fromEntries(location.hash.slice(1).split('&').filter(Boolean).map(kv => kv.split('=').map(decodeURIComponent)));
  const S = {
    theme: H.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'),
    view: H.view || 'builder',
    holdings: [['AAPL', 20], ['MSFT', 20], ['NVDA', 20], ['SIMO', 20], ['SIVB', 20]].map(([sym, w]) => ({ sym, w })),
    amount: 10000, period: '5Y', custom: !!H.custom, from: '2019-01-02', to: '2024-12-31',
    optionsOpen: !!H.options, strategy: 'hold', freq: 'Q', bench: 'QQQ', fees: 0, slip: 5, fill: 'open',
    search: H.search != null ? H.search : null, run: 'ok', log: false, banner: null, showAll: false, countdown: 42,
    scrub: H.scrub != null ? +H.scrub : null, sort: 'contrib',
  };
  const st = H.state;
  if (st === 'empty') { S.holdings = []; S.run = 'none'; }
  if (st === 'weights') { S.holdings = [['AAPL', 40], ['MSFT', 25], ['NVDA', 20], ['ARM', 7.5]].map(([sym, w]) => ({ sym, w })); S.run = 'none'; }
  if (st === 'full') { const syms = ['AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL', 'META', 'COST', 'SIMO']; S.holdings = Array.from({ length: 50 }, (_, i) => ({ sym: syms[i % 8], w: 2, fake: i >= 8 })); }
  if (st === 'badlink') { S.holdings.push({ sym: 'ZZZQ', w: 0, error: true }); S.holdings.forEach(h => { if (!h.error) h.w = 20; }); S.banner = 'badlink'; S.run = 'none'; }
  if (['loading', 'ratelimit', 'timeout', 'offline'].includes(st)) S.run = st;
  if (st === 'noresult') S.run = 'none';
  if (st === 'full' && S.search == null) S.search = null;

  document.documentElement.dataset.theme = S.theme;
  document.body.dataset.view = S.view;

  const nm = sym => (M.BY[sym] || { name: 'Not in the dataset' }).name;
  const total = () => S.holdings.reduce((s, h) => s + (+h.w || 0), 0);
  const rangeIdx = () => M.resolvePeriod(S.period === 'Custom' || S.custom ? 'Custom' : S.period, S.from, S.to);
  let R = null; // last result
  const compute = () => { R = M.simulate({ holdings: S.holdings.filter(h => !h.error && !h.fake), amount: S.amount, period: S.custom ? 'Custom' : S.period, from: S.from, to: S.to, bench: S.bench, strategy: S.strategy, freq: S.freq, fees: S.fees, slip: S.slip }); };

  /* ---------------- Builder ---------------- */
  function holdingRow(h, i) {
    const u = M.BY[h.sym];
    const [a] = [rangeIdx().a]; const startDate = M.ALL[a];
    let note = '';
    if (h.error) note = `<div class="note err">${I16('warning-triangle')}<span>No data for <span class="mono">${esc(h.sym)}</span>. Check the symbol or remove it.</span></div>`;
    else if (u.first && u.first > startDate) note = `<div class="note">${I16('info-circle')}<span>First trades ${fd(u.first)}, after your start. Its share is held as cash until then.</span></div>`;
    else if (u.last && u.last < startDate) note = `<div class="note">${I16('info-circle')}<span>Delisted before your start date, so it can’t be bought.</span></div>`;
    const tag = u && u.delisted ? `<span class="tag tag-delisted" title="Delisted">Delisted ${fd(u.delisted)}</span>` : '';
    return `<div class="holding${h.error ? ' error' : ''}" data-i="${i}">
      <div class="who"><div class="sym">${esc(h.sym)} ${h.error ? '<span class="tag tag-error">Unknown</span>' : ''}</div><div class="name">${esc(nm(h.sym))}</div>${tag ? `<div>${tag}</div>` : ''}</div>
      <label class="input num"><span class="sr-only">Weight for ${esc(h.sym)}</span><input inputmode="decimal" value="${(+h.w).toFixed(h.w % 1 ? 2 : 0)}" data-w="${i}"><span class="affix">%</span></label>
      <button class="icon-btn remove" aria-label="Remove ${esc(h.sym)}" data-rm="${i}">${I('xmark')}</button>
      ${note}</div>`;
  }
  function builder() {
    const n = S.holdings.length, full = n >= 50, t = total(), off = n && Math.abs(t - 100) > 0.005;
    const shown = S.showAll || n <= 8 ? S.holdings : S.holdings.slice(0, 6);
    const { a, b } = rangeIdx();
    const sessions = b - a + 1;
    const hasErr = S.holdings.some(h => h.error);
    let why = '';
    if (!n) why = 'Add at least one stock to run.';
    else if (hasErr) why = 'Fix or remove the unknown symbol to run.';
    else if (off) why = `Weights add up to ${t.toFixed(1)}%. Make them 100% to run.`;
    const stratLabel = S.strategy === 'hold' ? 'Buy and hold' : `Rebalance ${S.freq === 'M' ? 'monthly' : 'quarterly'}`;
    const banner = S.banner === 'badlink' ? `<div class="banner error" role="alert">${I('link')}<strong>This link has a symbol we don’t have</strong><p>We loaded the rest of the portfolio. Fix or remove <span class="mono">ZZZQ</span> below to run it.</p></div>` : '';
    return `
    <h1 class="page-title">New simulation</h1>
    <p class="lede">Daily Nasdaq prices from ${fd(M.DATA_START)} to ${fd(M.DATA_END)}, with delisted companies included.</p>
    ${banner}
    <section class="sec" aria-labelledby="h-port">
      <div class="sec-head"><h2 id="h-port">Portfolio</h2><span class="count${full ? ' full' : ''}">${n} / 50</span></div>
      <button class="input search-trigger${full ? ' disabled' : ''}" data-open-search ${full ? 'aria-disabled="true"' : ''}>${I('search')}<span>${full ? '50 is the most one run can hold' : 'Add a stock by symbol or name'}</span></button>
      ${n ? `<div class="holdings">${shown.map(holdingRow).join('')}
          ${shown.length < n ? `<div class="holdings-more"><button class="text-btn" data-showall>Show all ${n}</button></div>` : ''}</div>
        <div class="weights-bar">
          <button class="btn btn-secondary" data-equal>${I('percentage')}Equal weights</button>
          <div class="total${off ? ' off' : ''}" aria-live="polite">${off ? I('warning-triangle') : I('check')}<span>${t.toFixed(t % 1 ? 1 : 0)}%</span></div>
        </div>
        ${off ? `<p class="help warn weights-msg">${t < 100 ? (100 - t).toFixed(1) + '% not assigned yet.' : (t - 100).toFixed(1) + '% over.'} Adjust a weight or tap Equal weights.</p>` : ''}`
      : `<div class="empty-holdings"><h3>Start with a stock</h3><p class="help">Search by symbol or company name. Delisted companies are in here too, so a test shows what really happened to them.</p>
          <div class="quick"><button class="btn btn-secondary" data-quick="big">Big Tech five</button><button class="btn btn-secondary" data-quick="qqq">Just QQQ</button><button class="btn btn-secondary" data-quick="svb">With a failure: SIVB</button></div></div>`}
      <div class="field" style="margin-top:var(--space-6)"><label class="label" for="amt">Starting amount</label>
        <label class="input num amount"><span class="affix">$</span><input id="amt" inputmode="numeric" value="${S.amount.toLocaleString('en-US')}"></label></div>
    </section>
    <section class="sec" aria-labelledby="h-per">
      <div class="sec-head"><h2 id="h-per">Period</h2></div>
      <div class="seg" role="group" aria-label="Period">${['1M', '3M', '6M', 'YTD', '1Y', '3Y', '5Y', 'Max'].map(p => `<button aria-pressed="${!S.custom && S.period === p}" data-period="${p}">${p}</button>`).join('')}</div>
      ${S.custom ? `<div class="custom-dates">
          <div class="field"><label class="label" for="from">From</label><label class="input"><input id="from" type="text" value="${fd(S.from)}"></label></div>
          <div class="field"><label class="label" for="to">To</label><label class="input"><input id="to" type="text" value="${fd(S.to)}"></label></div></div>` : ''}
      <div class="range-readout"><span class="dates">${fd(M.ALL[a])} → ${fd(M.ALL[b])} · ${sessions.toLocaleString('en-US')} sessions</span>
        <button class="text-btn" data-custom>${S.custom ? 'Use a preset' : I('calendar') + 'Custom dates'}</button></div>
    </section>
    <details class="options" ${S.optionsOpen ? 'open' : ''}>
      <summary><h2>Options</h2><span class="sum">${stratLabel} · vs ${S.bench} · ${S.fees}+${S.slip} bps</span>${I('nav-arrow-down')}</summary>
      <div class="body">
        <div class="field"><span class="label">Strategy</span>
          <div class="choice-list" role="radiogroup" aria-label="Strategy">
            <div class="choice" role="radio" tabindex="0" aria-checked="${S.strategy === 'hold'}" data-strat="hold"><span class="dot"></span><span class="t">Buy and hold</span><span class="d">Buy once at the start and let the weights drift.</span></div>
            <div class="choice" role="radio" tabindex="0" aria-checked="${S.strategy === 'rebal'}" data-strat="rebal"><span class="dot"></span><span class="t">Rebalance</span><span class="d">Reset to your weights on a schedule.</span>
              ${S.strategy === 'rebal' ? `<div class="params"><div class="seg sans small" role="radiogroup" aria-label="How often"><button aria-checked="${S.freq === 'M'}" data-freq="M">Monthly</button><button aria-checked="${S.freq === 'Q'}" data-freq="Q">Quarterly</button></div></div>` : ''}</div>
            <div class="choice soon" aria-disabled="true"><span class="dot"></span><span class="t">More strategies later</span><span class="d">Momentum, moving-average crossover, mean reversion. Each brings its own settings here.</span></div>
          </div></div>
        <div class="field"><span class="label">Compare with</span>
          <div class="bench input" role="button" tabindex="0" data-open-search="bench">${I('search')}<span class="sym">${S.bench}</span><span class="muted" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px">${esc(nm(S.bench))}</span></div></div>
        <div class="pair">
          <div class="field"><label class="label" for="fees">Fees</label><label class="input num"><input id="fees" inputmode="decimal" value="${S.fees}"><span class="affix">bps</span></label></div>
          <div class="field"><label class="label" for="slip">Slippage</label><label class="input num"><input id="slip" inputmode="decimal" value="${S.slip}"><span class="affix">bps</span></label></div>
        </div>
        <p class="help" style="margin-top:calc(var(--space-4) * -1)">Charged on every buy and sell. 100 bps = 1%.</p>
        <div class="field"><span class="label">Trades fill at</span>
          <div class="seg sans" role="radiogroup" aria-label="Trades fill at"><button aria-checked="${S.fill === 'open'}" data-fill="open">Next open</button><button aria-checked="${S.fill === 'close'}" data-fill="close">Same-day close</button></div></div>
      </div>
    </details>
    <div class="actionbar">
      ${why ? `<p class="why">${I16('info-circle')}<span>${why}</span></p>` : ''}
      <button class="btn btn-primary btn-block" data-run ${why || S.run === 'loading' ? 'disabled' : ''}>${S.run === 'loading' ? '<span class="spinner" aria-hidden="true"></span>Running…' : 'Run simulation'}</button>
    </div>`;
  }

  /* ---------------- Search sheet ---------------- */
  function sheet() {
    if (S.search == null) return '';
    const forBench = S.searchFor === 'bench';
    const q = S.search, res = M.search(q), full = S.holdings.length >= 50 && !forBench;
    const have = new Set(S.holdings.map(h => h.sym));
    const rows = res.map((u, i) => {
      const added = !forBench && have.has(u.sym);
      const cover = u.delisted ? `<span class="tag tag-delisted">Delisted ${fd(u.delisted)}</span>` : `<span class="sub">Data from ${u.first ? fd(u.first) : '2016'}</span>`;
      return `<button class="result-row${i === 0 ? ' kbd' : ''}" data-add="${u.sym}" ${added || full ? 'aria-disabled="true"' : ''}>
        <span class="sym">${u.sym}</span>
        <span style="min-width:0;display:grid;gap:2px"><span class="name">${esc(u.name)}</span><span>${cover}</span></span>
        <span class="end">${added ? `<span class="added">${I('check')}</span>` : (full ? '' : I('plus'))}</span></button>`;
    }).join('');
    const body = !q ? `<p class="sheet-note">Try a symbol like <span class="mono">NVDA</span> or a name like <em>costco</em>.</p>`
      : res.length ? rows
        : `<div class="no-match"><h3>No match for “${esc(q)}”</h3><p class="help">The data covers Nasdaq listings since 2016. Check the spelling, or try the company name.</p></div>`;
    return `<div class="sheet" role="dialog" aria-label="${forBench ? 'Choose a benchmark' : 'Add a stock'}">
      <div class="sheet-head"><label class="input">${I('search')}<input id="q" value="${esc(q)}" placeholder="Symbol or company name" autocomplete="off" autocapitalize="characters" spellcheck="false"></label><button class="text-btn cancel" data-close-search>Cancel</button></div>
      ${full ? `<p class="sheet-note full">${I16('warning-triangle')}<span>Your portfolio has 50 stocks, the most one run can hold. Remove one to add another.</span></p>` : ''}
      ${res.length && q ? `<p class="sheet-note">${res.length} matches · listed and delisted</p>` : ''}
      <div class="sheet-list">${body}</div></div>`;
  }

  /* ---------------- Results ---------------- */
  function resultsBody() {
    if (S.run === 'none') return `<div class="sky-empty"><div class="glass"><h2>Results show up here</h2><p>Build a portfolio on the left, pick a period, and run it. You’ll see how it grew, how far it fell, and which holdings did the work.</p></div></div>`;
    if (S.run === 'loading') {
      const { a, b } = rangeIdx();
      return `<div aria-busy="true"><p class="loading-line"><span class="loading-disc" aria-hidden="true"></span>Simulating ${(b - a + 1).toLocaleString('en-US')} sessions…</p>
        <div class="skel" style="height:20px;width:60%;margin-top:var(--space-6)"></div><div class="skel" style="height:48px;width:45%;margin-top:var(--space-2)"></div>
        <div class="skel" style="height:var(--sim-chart-h);margin-top:var(--space-6)"></div>
        <div class="stats">${'<div class="stat"><div class="skel" style="height:14px;width:60%"></div><div class="skel" style="height:26px;width:70%;margin-top:8px"></div></div>'.repeat(4)}</div></div>`;
    }
    if (S.run === 'ratelimit') return `<div class="state-panel" role="alert">${I24('clock')}<h2>Too many runs in a short time</h2><p>To keep MICH Sim quick for everyone, each connection gets a limited number of runs a minute. Your portfolio is saved in this page.</p><div class="actions"><button class="btn btn-secondary" disabled>Try again in <span class="countdown">0:${String(S.countdown).padStart(2, '0')}</span></button></div></div>`;
    if (S.run === 'timeout') return `<div class="state-panel err" role="alert">${I24('warning-triangle')}<h2>This run took too long</h2><p>Runs stop after 10 seconds. Fewer holdings or a shorter period will finish faster.</p><div class="actions"><button class="btn btn-secondary" data-edit>Edit portfolio</button><button class="btn btn-secondary" data-run>Try again</button></div></div>`;
    if (S.run === 'offline') return `<div class="state-panel err" role="alert">${I24('wifi-off')}<h2>Can’t reach MICH Sim</h2><p>Check your connection, then try again. Nothing you entered has been lost.</p><div class="actions"><button class="btn btn-secondary" data-run>${I('refresh-double')}Try again</button></div></div>`;

    compute();
    const s = R.stats, b = R.bstats, beat = s.total - b.total;
    const strat = S.strategy === 'hold' ? 'Buy and hold' : `Rebalanced ${S.freq === 'M' ? 'monthly' : 'quarterly'}`;
    const evs = R.events.map(e => e.kind === 'delisted'
      ? `<li class="event">${I('log-out')}<span class="t"><span class="mono">${e.sym}</span> delisted and sold</span><span class="d">Sold at its last price, $${e.price.toFixed(2)}, for ${usd(e.proceeds)}. That cash stayed uninvested to the end.</span><span class="when">Last trade ${fd(e.last)} · delisted ${fd(e.date)}</span></li>`
      : `<li class="event">${I('database-warning')}<span class="t"><span class="mono">${e.sym}</span> missing ${e.n} sessions</span><span class="d">Its last price was carried forward over the gap.</span><span class="when">${fd(e.from)} – ${fd(e.to)}</span></li>`).join('');
    const C = [...R.contrib].sort((x, y) => S.sort === 'contrib' ? y.contrib - x.contrib : S.sort === 'ret' ? y.ret - x.ret : y.w - x.w);
    const maxC = Math.max(...C.map(c => Math.abs(c.contrib)));
    const rows = C.map(c => `<tr><td><span class="sym">${c.sym}${c.delisted ? ` <span class="tag tag-delisted">Delisted</span>` : ''}</span><span class="nm">${esc(c.name)}</span></td>
      <td class="col-wide">${c.w.toFixed(0)}%</td><td class="col-wide ${cls(c.ret)}">${pct(c.ret)}</td><td class="col-wide">${usd(c.end)}</td>
      <td><span class="${cls(c.contrib)}">${pp(c.contrib)}</span><span class="sub phone-sub">${c.w.toFixed(0)}% · ${pct(c.ret)}</span><span class="cbar ${c.contrib < 0 ? 'neg' : ''}" style="width:${Math.max(4, Math.abs(c.contrib) / maxC * 96)}px"></span></td></tr>`).join('');
    const sortTh = (k, label, extra = '') => `<th ${extra} ${S.sort === k ? 'aria-sort="descending"' : ''}><button data-sort="${k}">${label}${S.sort === k ? I16('nav-arrow-down') : ''}</button></th>`;
    return `
      <div class="headline">
        <p class="meta">${usd(R.amount)} · ${fd(R.dates[0])} → ${fd(R.dates[R.dates.length - 1])}</p>
        <p class="big">${usd(s.end)}</p>
        <p class="delta"><span class="${cls(s.total)}">${pct(s.total)}</span><span class="vs">${R.benchSym} ${pct(b.total)}</span></p>
        <p class="verdict">${beat >= 0 ? `Beat ${R.benchSym} by ${(beat * 100).toFixed(1)} points` : `Trailed ${R.benchSym} by ${Math.abs(beat * 100).toFixed(1)} points`}, with a deepest fall of ${pctU(s.mdd)}. ${strat}, ${S.holdings.filter(h => !h.error).length} holdings.</p>
      </div>
      <section class="chart-block" aria-label="Growth of ${usd(R.amount)}">
        <div class="chart-top"><div class="readout" id="readout"></div>
          <div class="seg small" role="radiogroup" aria-label="Scale"><button aria-checked="${!S.log}" data-log="0">Lin</button><button aria-checked="${S.log}" data-log="1">Log</button></div></div>
        <div class="chart" id="eq" role="img" aria-label="Equity curve of the portfolio against ${R.benchSym}"></div>
        <div class="dd-head"><h2>Drawdown</h2><span class="now" id="ddnow"></span></div>
        <div class="chart dd" id="dd" role="img" aria-label="Drawdown from the previous high"></div>
        <p class="chart-hint">Drag across either chart to read a date.</p>
      </section>
      <div class="stats">
        <div class="stat"><span class="k">Total return</span><span class="v ${cls(s.total)}">${pct(s.total)}</span><span class="c">${R.benchSym} ${pct(b.total)}</span></div>
        <div class="stat"><span class="k">CAGR</span><span class="v">${s.cagr == null ? '—' : pct(s.cagr)}</span><span class="c">${s.cagr == null ? 'Under a year' : R.benchSym + ' ' + pct(b.cagr)}</span></div>
        <div class="stat"><span class="k">Volatility</span><span class="v">${pctU(s.vol)}</span><span class="c">${R.benchSym} ${pctU(b.vol)}</span></div>
        <div class="stat"><span class="k">Sharpe</span><span class="v">${s.sharpe.toFixed(2)}</span><span class="c">${R.benchSym} ${b.sharpe.toFixed(2)}</span></div>
        <div class="stat wide"><span class="k">Max drawdown</span><div class="row"><span class="v neg">${pctU(s.mdd)}</span><span class="c">${R.benchSym} ${pctU(b.mdd)}</span></div>
          <span class="when">${fd(s.peak)} → ${fd(s.trough)}</span><span class="c">${s.recovered ? `Recovered ${fd(s.recovered)}, ${s.recoverSessions} sessions later` : 'Not recovered by the end'}</span></div>
      </div>
      <div class="results-lower">
        <section class="ev-sec"><div class="contrib-head"><h2 class="h">Events</h2><span class="count">${R.events.length}</span></div>
          ${R.events.length ? `<ul class="events" style="list-style:none;padding:0;margin-top:var(--space-3)">${evs}</ul>` : `<p class="help" style="margin-top:var(--space-3)">Nothing unusual: no delistings or missing data in this run.</p>`}</section>
        <section class="contrib-sec"><div class="contrib-head"><h2 class="h">What drove it</h2></div>
          <table class="contrib"><thead><tr><th>Holding</th>${sortTh('w', 'Weight', 'class="col-wide"')}${sortTh('ret', 'Return', 'class="col-wide"')}<th class="col-wide">End value</th>${sortTh('contrib', 'Contribution')}</tr></thead>
          <tbody>${rows}</tbody><tfoot><tr><td>Total</td><td class="col-wide">100%</td><td class="col-wide"></td><td class="col-wide">${usd(s.end)}</td><td>${pp(s.total)}</td></tr></tfoot></table></section>
      </div>
      <div class="footnote"><p>Returns use prices adjusted for splits and dividends; the prices quoted are as traded. Fees ${S.fees} bps and slippage ${S.slip} bps on each trade. Sharpe assumes a 0% risk-free rate.</p><p>Past performance on historical data. Data through ${fd(M.DATA_END)}.</p></div>`;
  }
  function results() {
    return `<div class="back-link phone-only-results"></div>${resultsBody()}`;
  }

  /* ---------------- Charts ---------------- */
  function drawCharts() {
    if (!R || S.run !== 'ok') return;
    const eqEl = document.getElementById('eq'), ddEl = document.getElementById('dd');
    if (!eqEl) return;
    const n = R.dates.length;
    const padR = 56, padB = 22, padT = 8;
    function frame(el) { const w = el.clientWidth, h = el.clientHeight; return { w, h, x: i => 16 + i / (n - 1) * (w - 16 - padR) }; }
    // Equity
    const f = frame(eqEl); const all = R.equity.concat(R.bench);
    let lo = Math.min(...all), hi = Math.max(...all);
    const tf = S.log ? Math.log : v => v; const tlo = tf(lo * .97), thi = tf(hi * 1.03);
    const y = v => padT + (1 - (tf(v) - tlo) / (thi - tlo)) * (f.h - padT - padB);
    const path = arr => arr.map((v, i) => (i ? 'L' : 'M') + f.x(i).toFixed(1) + ',' + y(v).toFixed(1)).join('');
    const ticks = niceTicks(lo, hi, S.log);
    const yrs = []; for (let i = 1; i < n; i++) if (R.dates[i].slice(0, 4) !== R.dates[i - 1].slice(0, 4)) yrs.push(i);
    const xt = yrs.length >= 2 ? yrs.filter((_, k) => yrs.length < 7 || k % 2 === 0).map(i => [i, R.dates[i].slice(0, 4)]) : monthTicks();
    function monthTicks() { const out = []; for (let i = 1; i < n; i++) if (R.dates[i].slice(5, 7) !== R.dates[i - 1].slice(5, 7)) out.push(i); const step = Math.ceil(out.length / 4); return out.filter((_, k) => k % step === 0).map(i => [i, fdShort(R.dates[i]).split(' ')[0]]); }
    const evX = R.events.filter(e => e.kind === 'delisted').map(e => R.dates.findIndex(d => d > e.last)).filter(i => i > 0);
    const gid = 'g' + Math.random().toString(36).slice(2, 7);
    eqEl.innerHTML = `<svg viewBox="0 0 ${f.w} ${f.h}" preserveAspectRatio="none">
      <defs><linearGradient id="${gid}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="var(--data-1)" stop-opacity=".16"/><stop offset="1" stop-color="var(--data-1)" stop-opacity="0"/></linearGradient></defs>
      ${ticks.map(t => `<line class="grid" x1="16" x2="${f.w - padR + 8}" y1="${y(t)}" y2="${y(t)}"/><text class="axis" x="${f.w - padR + 12}" y="${y(t) + 4}">${t >= 1000 ? '$' + (t / 1000).toLocaleString('en-US', { maximumFractionDigits: 1 }) + 'k' : '$' + t}</text>`).join('')}
      ${xt.map(([i, l]) => `<text class="axis" x="${f.x(i)}" y="${f.h - 4}" text-anchor="middle">${l}</text>`).join('')}
      ${evX.map(i => `<line class="ev-line" x1="${f.x(i)}" x2="${f.x(i)}" y1="${padT}" y2="${f.h - padB}"/><path class="ev" d="M${f.x(i) - 5},${f.h - padB} l5,-8 l5,8z"/>`).join('')}
      <path d="${path(R.equity)}L${f.x(n - 1)},${f.h - padB}L${f.x(0)},${f.h - padB}Z" fill="url(#${gid})"/>
      <path class="l2" d="${path(R.bench)}"/><path class="l1" d="${path(R.equity)}"/>
      <g id="eqc" style="display:none"><line class="cursor" y1="${padT}" y2="${f.h - padB}"/><circle class="dot2" r="4"/><circle class="dot1" r="5"/></g></svg>`;
    // Drawdown
    const g = frame(ddEl); const dmin = Math.min(...R.dd, -.05);
    const yd = v => 4 + (v / dmin) * (g.h - 4 - padB);
    const dpath = R.dd.map((v, i) => (i ? 'L' : 'M') + g.x(i).toFixed(1) + ',' + yd(v).toFixed(1)).join('');
    const dt = [0, dmin / 2, dmin].map(v => Math.round(v * 20) / 20);
    const ti = R.dates.indexOf(R.stats.trough);
    ddEl.innerHTML = `<svg viewBox="0 0 ${g.w} ${g.h}" preserveAspectRatio="none">
      ${dt.map(t => `<line class="${t === 0 ? 'zero' : 'grid'}" x1="16" x2="${g.w - padR + 8}" y1="${yd(t)}" y2="${yd(t)}"/><text class="axis" x="${g.w - padR + 12}" y="${yd(t) + 4}">${t === 0 ? '0%' : pctU(t, 0)}</text>`).join('')}
      <path class="dd-area" d="${dpath}L${g.x(n - 1)},${yd(0)}L${g.x(0)},${yd(0)}Z"/><path class="dd-line" d="${dpath}"/>
      <circle class="dd-mark" cx="${g.x(ti)}" cy="${yd(R.dd[ti])}" r="3.5"/>
      <g id="ddc" style="display:none"><line class="cursor" y1="4" y2="${g.h - padB}"/><circle class="dot1" r="4" style="fill:var(--negative)"/></g></svg>`;

    function setCursor(i) {
      const live = i != null; const k = live ? i : n - 1;
      const ec = document.getElementById('eqc'), dc = document.getElementById('ddc');
      ec.style.display = dc.style.display = live ? '' : 'none';
      if (live) {
        ec.querySelector('line').setAttribute('x1', f.x(k)); ec.querySelector('line').setAttribute('x2', f.x(k));
        ec.querySelector('.dot1').setAttribute('cx', f.x(k)); ec.querySelector('.dot1').setAttribute('cy', y(R.equity[k]));
        ec.querySelector('.dot2').setAttribute('cx', f.x(k)); ec.querySelector('.dot2').setAttribute('cy', y(R.bench[k]));
        dc.querySelector('line').setAttribute('x1', g.x(k)); dc.querySelector('line').setAttribute('x2', g.x(k));
        dc.querySelector('circle').setAttribute('cx', g.x(k)); dc.querySelector('circle').setAttribute('cy', yd(R.dd[k]));
      }
      const pr = R.equity[k] / R.amount - 1, br = R.bench[k] / R.amount - 1;
      document.getElementById('readout').innerHTML = `<span class="date${live ? ' live' : ''}">${live ? fd(R.dates[k]) : 'End · ' + fd(R.dates[k])}</span>
        <div class="legend"><span class="item"><span class="swatch"></span><span class="lbl">Portfolio</span>${usd(R.equity[k])} <span class="${cls(pr)}">${pct(pr)}</span></span>
        <span class="item"><span class="swatch b"></span><span class="lbl">${R.benchSym}</span>${usd(R.bench[k])} <span class="muted">${pct(br)}</span></span></div>`;
      document.getElementById('ddnow').innerHTML = `<span class="${R.dd[k] < 0 ? 'neg' : 'muted'}">${R.dd[k] < -0.0005 ? pctU(R.dd[k]) + ' from high' : 'At a high'}</span>`;
    }
    [eqEl, ddEl].forEach(el => {
      const at = e => { const r = el.getBoundingClientRect(); const fr = el === eqEl ? f : g; return Math.max(0, Math.min(n - 1, Math.round((e.clientX - r.left - 16) / (fr.w - 16 - padR) * (n - 1)))); };
      el.onpointerdown = e => { try { el.setPointerCapture(e.pointerId); } catch (_) { } setCursor(at(e)); };
      el.onpointermove = e => { if (e.pointerType === 'mouse' || el.hasPointerCapture(e.pointerId)) setCursor(at(e)); };
      el.onpointerup = el.onpointercancel = el.onpointerleave = () => setCursor(S.scrub != null ? Math.round(S.scrub * (n - 1)) : null);
    });
    setCursor(S.scrub != null ? Math.round(S.scrub * (n - 1)) : null);
  }
  function niceTicks(lo, hi, log) {
    if (log) { const out = []; for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) for (const m of [1, 2, 5]) { const v = m * 10 ** e; if (v >= lo * .97 && v <= hi * 1.03) out.push(v); } return out.length > 5 ? out.filter((_, i) => i % 2 === 0) : out; }
    const span = hi - lo, raw = span / 4, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw);
    const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v); return out;
  }

  /* ---------------- Render + events ---------------- */
  const toast = msg => { let t = document.querySelector('.toast'); if (!t) { t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); document.body.append(t); } t.textContent = msg; t.classList.add('show'); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2200); };
  function render() {
    document.body.dataset.view = S.view;
    document.body.classList.toggle('search-open', S.search != null);
    document.querySelector('.topbar .phone-only-results').style.display = '';
    document.getElementById('builder').innerHTML = builder();
    document.getElementById('results').innerHTML = results();
    document.getElementById('sheet').innerHTML = sheet();
    const trig = document.querySelector('[data-open-search]'); if (trig) document.documentElement.style.setProperty('--pop-top', trig.getBoundingClientRect().top + 'px');
    document.getElementById('theme').innerHTML = I(S.theme === 'dark' ? 'sun-light' : 'half-moon');
    document.getElementById('theme').setAttribute('aria-label', S.theme === 'dark' ? 'Switch to Day' : 'Switch to Dusk');
    document.querySelector('[data-share]').disabled = S.run !== 'ok';
    requestAnimationFrame(drawCharts);
  }
  function run() {
    S.run = 'loading'; S.view = 'results'; render(); scrollTo(0, 0);
    setTimeout(() => { S.run = 'ok'; render(); }, 900);
  }
  function equalise() { const n = S.holdings.length; const base = Math.floor(10000 / n) / 100; S.holdings.forEach((h, i) => h.w = i === 0 ? +(100 - base * (n - 1)).toFixed(2) : base); }
  const QUICK = { big: [['AAPL', 20], ['MSFT', 20], ['NVDA', 20], ['AMZN', 20], ['GOOGL', 20]], qqq: [['QQQ', 100]], svb: [['AAPL', 25], ['MSFT', 25], ['NVDA', 25], ['SIVB', 25]] };
  document.addEventListener('click', e => {
    const t = e.target.closest('button, [data-strat], [data-open-search], summary'); if (!t) return;
    const d = t.dataset;
    if ('openSearch' in d && !t.classList.contains('disabled')) { S.searchFor = d.openSearch || 'holding'; S.search = ''; render(); document.getElementById('q')?.focus(); }
    else if ('closeSearch' in d) { S.search = null; render(); }
    else if (d.add && t.getAttribute('aria-disabled') !== 'true') { if (S.searchFor === 'bench') S.bench = d.add; else { const eq = S.holdings.length && S.holdings.every(h => Math.abs(h.w - S.holdings[0].w) < 0.02) && Math.abs(total() - 100) < .01; S.holdings.push({ sym: d.add, w: 0 }); if (eq) equalise(); } S.search = null; render(); }
    else if ('rm' in d) { S.holdings.splice(+d.rm, 1); if (!S.holdings.some(h => h.error)) S.banner = null; render(); }
    else if ('equal' in d) { equalise(); render(); }
    else if (d.period) { S.period = d.period; S.custom = false; render(); }
    else if ('custom' in d) { S.custom = !S.custom; render(); }
    else if (d.strat) { S.strategy = d.strat; render(); }
    else if (d.freq) { S.freq = d.freq; render(); }
    else if (d.fill) { S.fill = d.fill; render(); }
    else if (d.quick) { S.holdings = QUICK[d.quick].map(([sym, w]) => ({ sym, w })); render(); }
    else if ('showall' in d) { S.showAll = true; render(); }
    else if ('run' in d && !t.disabled) run();
    else if ('edit' in d || 'back' in d) { S.view = 'builder'; render(); scrollTo(0, 0); }
    else if (d.log) { S.log = d.log === '1'; render(); }
    else if (d.sort) { S.sort = d.sort; render(); }
    else if ('share' in d) { const url = location.origin + location.pathname + '?h=AAPL:20,MSFT:20,NVDA:20,SIMO:20,SIVB:20&p=5Y&a=10000&s=hold&b=QQQ&f=0&sl=5'; if (navigator.share && matchMedia('(pointer: coarse)').matches) navigator.share({ title: 'MICH Sim run', url }).catch(() => { }); else { navigator.clipboard?.writeText(url); toast('Link copied. It opens this exact run.'); } }
    else if (t.id === 'theme') { S.theme = S.theme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = S.theme; render(); }
    else if (t.tagName === 'SUMMARY') { setTimeout(() => { S.optionsOpen = t.parentElement.open; }, 0); }
  });
  document.addEventListener('input', e => {
    if (e.target.id === 'q') { S.search = e.target.value; const pos = e.target.selectionStart; render(); const q = document.getElementById('q'); q.focus(); q.setSelectionRange(pos, pos); }
    if (e.target.dataset.w != null) { S.holdings[+e.target.dataset.w].w = parseFloat(e.target.value) || 0; const t = total(), off = Math.abs(t - 100) > .005; const el = document.querySelector('.total'); el.classList.toggle('off', off); el.querySelector('span:last-child').textContent = t.toFixed(t % 1 ? 1 : 0) + '%'; }
  });
  document.addEventListener('change', e => { if (e.target.dataset.w != null) render(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && S.search != null) { S.search = null; render(); } });
  addEventListener('scroll', () => document.querySelector('.topbar').classList.toggle('scrolled', scrollY > 4), { passive: true });
  let rz; addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(drawCharts, 100); });
  if (S.run === 'ratelimit') setInterval(() => { if (S.countdown > 0) { S.countdown--; const c = document.querySelector('.countdown'); if (c) c.textContent = '0:' + String(S.countdown).padStart(2, '0'); } }, 1000);
  render();
})();
