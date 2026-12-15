"use client";
import { useMemo, useState } from "react";
import type { Overlay, RunEvent, Stats } from "@/lib/types";
import { cls, fd, num, pct, pctU, usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { DrawdownChart, EquityChart } from "./Charts";

/** The three blocks every results screen shares: headline, chart block (equity + drawdown), stats grid.
 *  Used by the public simulator (Results) and the private options page (OptionsResults). */

/** An overlay from another index reads `Collar 95/110 \u00b7 SPY`: keep `95/110 \u00b7 SPY` together so a narrow stat cell never ends a line on the dot. */
const keepIndex = (label: string) => label.replace(" \u00b7 ", "\u00a0\u00b7\u00a0");

export function Headline({ amount, from, to, p, b, bench, tail, overlay }: {
  amount: number; from: string; to: string; p: Stats; b: Stats; bench: string; tail?: string; overlay?: Overlay | null;
}) {
  const beat = p.total_return - b.total_return;
  return (
    <div className="headline">
      <p className="meta">{joinMeta([usd(amount), `${fd(from)} → ${fd(to)}`])}</p>
      <p className="big">{usd(p.end_value)}</p>
      <p className="delta"><span className={cls(p.total_return)}>{pct(p.total_return)}</span><span className="vs">{bench} {pct(b.total_return)}</span>{overlay && <span className="vs">{keepIndex(overlay.label)} {pct(overlay.stats.total_return)}</span>}</p>
      <p className="verdict">
        {beat >= 0 ? `Beat ${bench} by ${(beat * 100).toFixed(1)} points` : `Trailed ${bench} by ${Math.abs(beat * 100).toFixed(1)} points`}
        , with a deepest fall of {pctU(p.max_drawdown.depth)}.{tail ? ` ${tail}` : ""}
      </p>
    </div>
  );
}

export interface ChartSeries { dates: string[]; portfolio: number[]; benchmark: number[]; drawdown: number[]; benchmark_drawdown?: number[] }

/** Equity and drawdown charts with the shared readout. `seriesLabel` names the first line in the legend ("Portfolio",
 *  "Strategy"). `benchDrawdown` also draws the benchmark's drawdown (the options page does, the public simulator does not);
 *  `hint` shows the drag hint. */
export function ChartBlock({ amount, series, p, bench, seriesLabel, events, hint, benchDrawdown = false, log, setLog, chartLabel, overlay }: {
  amount: number; series: ChartSeries; p: Stats; bench: string; seriesLabel: string; events: RunEvent[]; hint: boolean; benchDrawdown?: boolean;
  log: boolean; setLog: (v: boolean) => void; chartLabel: string; overlay?: Overlay | null;
}) {
  const [cursor, setCursor] = useState<number | null>(null);
  const n = series.dates.length;
  const k = Math.min(cursor ?? n - 1, n - 1); // a cursor left over from a longer series must not point past the end
  const live = cursor != null;
  const chart = useMemo(() => ({
    dates: series.dates, portfolio: series.portfolio, benchmark: series.benchmark, drawdown: series.drawdown,
    benchmarkDrawdown: benchDrawdown ? series.benchmark_drawdown : undefined, troughDate: p.max_drawdown.trough_date, events,
    overlay: overlay?.portfolio, overlayDrawdown: overlay?.drawdown,
  }), [series, events, benchDrawdown, p.max_drawdown.trough_date, overlay]);
  const ddNow = series.drawdown[k];
  const bddNow = benchDrawdown ? series.benchmark_drawdown?.[k] : undefined;

  return (
    <section className="chart-block" aria-label={`Growth of ${usd(amount)}`}>
      <div className="chart-top">
        <div className="readout">
          <span className={`date${live ? " live" : ""}`}>{live ? fd(series.dates[k]) : joinMeta(["End", fd(series.dates[k])])}</span>
          <div className="legend">
            <span className="item"><span className="swatch" /><span className="lbl">{seriesLabel}</span>{usd(series.portfolio[k])} <span className={cls(series.portfolio[k] / amount - 1)}>{pct(series.portfolio[k] / amount - 1)}</span></span>
            {overlay && <span className="item"><span className="swatch c" /><span className="lbl">{overlay.label}</span>{usd(overlay.portfolio[k])} <span className="muted">{pct(overlay.portfolio[k] / amount - 1)}</span></span>}
            <span className="item"><span className="swatch b" /><span className="lbl">{bench}</span>{usd(series.benchmark[k])} <span className="muted">{pct(series.benchmark[k] / amount - 1)}</span></span>
          </div>
        </div>
        <div className="seg small" role="radiogroup" aria-label="Scale">
          <button role="radio" aria-checked={!log} onClick={() => setLog(false)}>Lin</button>
          <button role="radio" aria-checked={log} onClick={() => setLog(true)}>Log</button>
        </div>
      </div>
      <EquityChart data={chart} log={log} cursor={cursor} setCursor={setCursor} label={chartLabel} />
      <div className="dd-head"><h2>Drawdown</h2><span className="now">
        <span className={ddNow < 0 ? "neg" : "muted"}>{ddNow < -0.0005 ? pctU(ddNow) + " from high" : "At a high"}</span>
        {bddNow != null && <>{" "}<span className="vs">{bench} {bddNow < -0.0005 ? pctU(bddNow) : "0.0%"}</span></>}
      </span></div>
      <DrawdownChart data={chart} cursor={cursor} setCursor={setCursor} />
      {hint && <p className="chart-hint">Drag across either chart to read a date.</p>}
    </section>
  );
}

/** The five-figure grid. CAGR is blanked below `minYears` (MICH: 1; the options page counts a calendar year, about 0.99, as full). */
export function StatsGrid({ p, b, bench, minYears = 1, overlay }: { p: Stats; b: Stats; bench: string; minYears?: number; overlay?: Overlay | null }) {
  const dd = p.max_drawdown, bdd = b.max_drawdown, o = overlay?.stats;
  const cagr = p.years >= minYears && p.cagr != null;
  const oc = (text: string | null | undefined) => (overlay && text != null ? <span className="c o">{keepIndex(overlay.label)} {text}</span> : null); // the overlay's own line in a cell
  return (
    <div className="stats">
      <div className="stat"><span className="k">Total return</span><span className={`v ${cls(p.total_return)}`}>{pct(p.total_return)}</span><span className="c">{bench} {pct(b.total_return)}</span>{oc(o && pct(o.total_return))}</div>
      <div className="stat"><span className="k">CAGR</span><span className="v">{cagr ? pct(p.cagr) : "\u2014"}</span><span className="c">{cagr ? `${bench} ${pct(b.cagr)}` : "Under a year"}</span>{oc(o && pct(o.cagr))}</div>
      <div className="stat"><span className="k">Volatility</span><span className="v">{pctU(p.volatility)}</span><span className="c">{bench} {pctU(b.volatility)}</span>{oc(o && pctU(o.volatility))}</div>
      <div className="stat"><span className="k">Sharpe</span><span className="v">{p.sharpe == null ? "\u2014" : p.sharpe.toFixed(2)}</span><span className="c">{bench} {b.sharpe == null ? "\u2014" : b.sharpe.toFixed(2)}</span>{oc(o && (o.sharpe == null ? "\u2014" : o.sharpe.toFixed(2)))}</div>
      <div className="stat wide">
        <span className="k">Max drawdown</span>
        <div className="row"><span className="v neg">{pctU(dd.depth)}</span><span className="c">{bench} {pctU(bdd.depth)}</span>{oc(o && pctU(o.max_drawdown.depth))}</div>
        <span className="when">{fd(dd.peak_date)} → {fd(dd.trough_date)}</span>
        <span className="c">{dd.recovery_date ? `Recovered ${fd(dd.recovery_date)}, ${num(dd.sessions_to_recovery ?? 0)} sessions later` : dd.depth < 0 ? "Not recovered by the end" : "No fall in this period"}</span>
      </div>
    </div>
  );
}
