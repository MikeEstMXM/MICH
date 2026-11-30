/* MICH Sim mock data. EVERYTHING HERE IS SYNTHETIC: prices are seeded random walks shaped
   to look plausible, delist dates and gaps are illustrative. Nothing is read from the real dataset. */
(function () {
  const DATA_START = '2016-01-04', DATA_END = '2026-11-27';

  const UNIVERSE = [
    { sym: 'AAPL', name: 'Apple Inc.', mu: .20, sig: .28, beta: 1.0 },
    { sym: 'MSFT', name: 'Microsoft Corporation', mu: .18, sig: .25, beta: 1.0 },
    { sym: 'NVDA', name: 'NVIDIA Corporation', mu: .55, sig: .50, beta: 1.6 },
    { sym: 'AMZN', name: 'Amazon.com, Inc.', mu: .14, sig: .32, beta: 1.2 },
    { sym: 'GOOGL', name: 'Alphabet Inc. Class A', mu: .16, sig: .28, beta: 1.0 },
    { sym: 'META', name: 'Meta Platforms, Inc. Class A', mu: .22, sig: .40, beta: 1.3 },
    { sym: 'COST', name: 'Costco Wholesale Corporation', mu: .16, sig: .20, beta: .6 },
    { sym: 'SIMO', name: 'Silicon Motion Technology Corporation ADS', mu: -.12, sig: .42, beta: 1.1, gap: { from: '2022-06-14', to: '2022-06-15', n: 2 } },
    { sym: 'SIVB', name: 'SVB Financial Group', mu: -.15, sig: .45, beta: 1.3, delisted: '2023-03-28', last: '2023-03-09', lastPx: 106.04 },
    { sym: 'SIRI', name: 'Sirius XM Holdings Inc.', mu: -.05, sig: .30, beta: .8 },
    { sym: 'SIGA', name: 'SIGA Technologies, Inc.', mu: .10, sig: .55, beta: .5 },
    { sym: 'SINA', name: 'SINA Corporation', mu: 0, sig: .40, beta: 1, delisted: '2021-03-23', last: '2021-03-22' },
    { sym: 'SINT', name: 'SINTX Technologies, Inc.', mu: -.4, sig: .9, beta: 1 },
    { sym: 'SITM', name: 'SiTime Corporation', mu: .2, sig: .6, beta: 1.4, first: '2019-11-13' },
    { sym: 'ATVI', name: 'Activision Blizzard, Inc.', mu: .08, sig: .28, beta: .7, delisted: '2023-10-13', last: '2023-10-12' },
    { sym: 'RIVN', name: 'Rivian Automotive, Inc. Class A', mu: -.2, sig: .7, beta: 1.6, first: '2021-11-10' },
    { sym: 'QQQ', name: 'Invesco QQQ Trust, Series 1', mu: .13, sig: .21, beta: 1.0, etf: true },
    { sym: 'ARM', name: 'Arm Holdings plc ADS', mu: .3, sig: .6, beta: 1.5, first: '2023-09-14' },
  ];
  const BY = Object.fromEntries(UNIVERSE.map(u => [u.sym, u]));

  // Weekday sessions (the real app uses calendar.parquet; holidays ignored here).
  function sessions(from, to) {
    const out = []; const d = new Date(from + 'T12:00:00Z'); const end = new Date(to + 'T12:00:00Z');
    while (d <= end) { const w = d.getUTCDay(); if (w && w < 6) out.push(d.toISOString().slice(0, 10)); d.setUTCDate(d.getUTCDate() + 1); }
    return out;
  }
  const ALL = sessions(DATA_START, DATA_END);

  function rng(seed) { return function () { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }
  function gauss(r) { let u = 0, v = 0; while (!u) u = r(); while (!v) v = r(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); }
  const REGIME = { 2016: .08, 2017: .28, 2018: -.05, 2019: .32, 2020: .40, 2021: .25, 2022: -.38, 2023: .45, 2024: .24, 2025: .14, 2026: .12 };
  const shock = { '2020-02-24': -0.04, '2020-03-09': -0.07, '2020-03-12': -0.09, '2020-03-16': -0.11, '2020-03-24': .08, '2025-04-03': -0.05, '2025-04-04': -0.06, '2025-04-09': .11 };

  // Market factor, then each symbol as beta * market + idiosyncratic noise. Adjusted closes.
  const mr = rng(99); const MKT = [0];
  for (let i = 1; i < ALL.length; i++) { const y = +ALL[i].slice(0, 4); MKT.push(shock[ALL[i]] ?? (REGIME[y] / 252 + gauss(mr) * .15 / Math.sqrt(252))); }
  const PX = {};
  UNIVERSE.forEach((u, k) => {
    const r = rng(101 + k * 17); let p = 100; const s = [];
    for (let i = 0; i < ALL.length; i++) {
      const d = ALL[i];
      if (u.first && d < u.first) { s.push(null); continue; }
      if (u.last && d > u.last) { s.push(null); continue; }
      if (i) p *= Math.exp(u.beta * MKT[i] + (u.mu - .12 * u.beta) / 252 + gauss(r) * Math.sqrt(Math.max(u.sig ** 2 - (u.beta * .15) ** 2, .01)) / Math.sqrt(252));
      if (u.sym === 'SIVB' && d >= '2023-03-01') p *= d >= '2023-03-08' ? .7 : .98; // the run on the bank
      s.push(p);
    }
    if (u.lastPx) { const li = s.findLastIndex(v => v != null); const f = u.lastPx / s[li]; for (let i = 0; i < s.length; i++) if (s[i] != null) s[i] *= f; }
    PX[u.sym] = s;
  });

  function idxOnOrAfter(d) { const i = ALL.findIndex(x => x >= d); return i < 0 ? ALL.length - 1 : i; }
  function idxOnOrBefore(d) { const i = ALL.findLastIndex(x => x <= d); return i < 0 ? 0 : i; }

  function resolvePeriod(p, from, to) {
    const end = DATA_END; const e = new Date(end + 'T12:00:00Z');
    const back = { '1M': [0, 1], '3M': [0, 3], '6M': [0, 6], '1Y': [1, 0], '3Y': [3, 0], '5Y': [5, 0] };
    let start;
    if (p === 'Max') start = DATA_START;
    else if (p === 'YTD') start = end.slice(0, 4) + '-01-01';
    else if (p === 'Custom') { return { a: idxOnOrAfter(from), b: idxOnOrBefore(to) }; }
    else { const d = new Date(e); d.setUTCFullYear(d.getUTCFullYear() - back[p][0]); d.setUTCMonth(d.getUTCMonth() - back[p][1]); start = d.toISOString().slice(0, 10); }
    return { a: idxOnOrAfter(start), b: ALL.length - 1 };
  }

  // Buy and hold (or rebalance) on the synthetic closes. Mirrors what the engine will report.
  function simulate({ holdings, amount, period, from, to, bench, strategy, freq, fees, slip }) {
    const { a, b } = resolvePeriod(period, from, to);
    const dates = ALL.slice(a, b + 1);
    const cost = (fees + slip) / 1e4;
    const H = holdings.map(h => ({ ...h, u: BY[h.sym], px: PX[h.sym].slice(a, b + 1) }));
    let cash = 0; const pos = H.map(h => {
      const p0 = h.px[0]; const alloc = amount * h.w / 100;
      if (p0 == null) { cash += alloc; return 0; }
      return alloc * (1 - cost) / p0;
    });
    const events = [];
    const equity = [], hv = H.map(() => []);
    const liquidated = H.map(() => false);
    for (let i = 0; i < dates.length; i++) {
      let v = cash;
      H.forEach((h, k) => {
        let p = h.px[i];
        if (p == null && pos[k] && !liquidated[k] && i > 0 && h.px[i - 1] != null) {
          const proceeds = pos[k] * h.px[i - 1] * (1 - cost);
          cash += proceeds; v += proceeds; liquidated[k] = true; pos[k] = 0;
          events.push({ kind: 'delisted', sym: h.sym, date: h.u.delisted, last: h.u.last, price: h.px[i - 1], proceeds });
          hv[k].push(0); return;
        }
        const val = p == null ? 0 : pos[k] * p; v += val; hv[k].push(val);
      });
      if (strategy === 'rebal' && i > 0 && i < dates.length - 1) {
        const m = +dates[i].slice(5, 7), mn = +dates[i + 1].slice(5, 7);
        const turn = m !== mn && (freq === 'M' || m % 3 === 0);
        if (turn) { // rebalance into live holdings at today's close
          const live = H.map((h, k) => h.px[i] != null && !liquidated[k]);
          const wl = H.reduce((s, h, k) => s + (live[k] ? h.w : 0), 0);
          let traded = 0;
          H.forEach((h, k) => { if (!live[k]) return; const tgt = v * h.w / wl; traded += Math.abs(tgt - pos[k] * h.px[i]); });
          const vv = v - traded * cost; cash = 0;
          H.forEach((h, k) => { pos[k] = live[k] ? (vv * h.w / wl) / h.px[i] : 0; });
          v = vv;
        }
      }
      equity.push(v);
    }
    H.forEach(h => { if (h.u.gap && h.u.gap.from >= dates[0] && h.u.gap.to <= dates[dates.length - 1]) events.push({ kind: 'gap', sym: h.sym, ...h.u.gap }); });
    const bp = PX[bench].slice(a, b + 1); const benchEq = bp.map(p => amount * p / bp[0]);

    const st = stats(equity, dates, amount), bst = stats(benchEq, dates, amount);
    const contrib = H.map((h, k) => {
      const start = amount * h.w / 100;
      const endVal = liquidated[k] ? events.find(e => e.sym === h.sym && e.kind === 'delisted').proceeds : hv[k][hv[k].length - 1];
      return { sym: h.sym, name: h.u.name, w: h.w, ret: endVal / start - 1, contrib: (endVal - start) / amount, end: endVal, delisted: !!h.u.delisted && liquidated[k] };
    });
    return { dates, equity, bench: benchEq, benchSym: bench, stats: st, bstats: bst, contrib, events, amount, dd: drawdown(equity) };
  }

  function drawdown(eq) { let pk = eq[0]; return eq.map(v => { pk = Math.max(pk, v); return v / pk - 1; }); }
  function stats(eq, dates, base) {
    const n = eq.length; const r = []; for (let i = 1; i < n; i++) r.push(eq[i] / eq[i - 1] - 1);
    const mean = r.reduce((s, x) => s + x, 0) / r.length; const sd = Math.sqrt(r.reduce((s, x) => s + (x - mean) ** 2, 0) / (r.length - 1));
    const total = eq[n - 1] / base - 1; const years = (n - 1) / 252;
    let pk = eq[0], pi = 0, mdd = 0, mp = 0, mt = 0;
    for (let i = 0; i < n; i++) { if (eq[i] > pk) { pk = eq[i]; pi = i; } const d = eq[i] / pk - 1; if (d < mdd) { mdd = d; mp = pi; mt = i; } }
    let rec = null; for (let i = mt; i < n; i++) if (eq[i] >= eq[mp]) { rec = i; break; }
    return { total, cagr: years >= 1 ? (1 + total) ** (1 / years) - 1 : null, vol: sd * Math.sqrt(252), sharpe: mean / sd * Math.sqrt(252), mdd, peak: dates[mp], trough: dates[mt], recovered: rec == null ? null : dates[rec], recoverSessions: rec == null ? null : rec - mt, end: eq[n - 1] };
  }

  function search(q) {
    q = q.trim().toUpperCase(); if (!q) return [];
    const hit = UNIVERSE.filter(u => !u.etf || true).filter(u => u.sym.startsWith(q) || u.name.toUpperCase().includes(q));
    return hit.sort((x, y) => (y.sym === q) - (x.sym === q) || (y.sym.startsWith(q)) - (x.sym.startsWith(q)) || x.sym.localeCompare(y.sym)).slice(0, 20);
  }

  window.MOCK = { DATA_START, DATA_END, UNIVERSE, BY, ALL, simulate, search, resolvePeriod };
})();
