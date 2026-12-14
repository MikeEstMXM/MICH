"use client";
import { useMemo, useState } from "react";
import type { Meta, RunResult, RunEvent } from "@/lib/types";
import { cls, fd, num, pct, pctU, pp, price, usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { Icon } from "./Icon";
import { DrawdownChart, EquityChart } from "./Charts";

function strategyLabel(meta: Meta | null, key: string, params: Record<string, string>): string {
  const spec = meta?.strategies.find((s) => s.key === key);
  if (!spec) return key;
  const bits = spec.params.map((p) => p.choices?.find((c) => c.value === (params[p.name] ?? String(p.default)))?.label ?? `${p.label} ${params[p.name] ?? p.default}`);
  return bits.length ? `${spec.label}, ${bits.join(", ").toLowerCase()}` : spec.label;
}

function EventItem({ e, strategy }: { e: RunEvent; strategy: string }) {
  const sym = <span className="mono">{e.symbol ?? "?"}</span>;
  const d = e as Record<string, unknown>;
  if (e.kind === "delisting") {
    return (
      <li className="event">
        <Icon name="log-out" />
        <span className="t">{sym} stopped trading and was sold</span>
        <span className="d">
          Sold at its last price, {price(Number(d.last_close ?? d.price))}, for {usd(Number(d.proceeds))}.{" "}
          {strategy === "rebal" ? "That cash goes back into the portfolio at the next rebalance." : "That cash stayed uninvested to the end."}
        </span>
        <span className="when">{joinMeta([`Last trade ${fd(String(d.last_trade ?? e.date))}`, d.delist_date ? `delisted ${fd(String(d.delist_date))}` : null])}</span>
      </li>
    );
  }
  if (e.kind === "data_gap") {
    return (
      <li className="event">
        <Icon name="database-warning" />
        <span className="t">{sym} missing {String(d.sessions)} session{d.sessions === 1 ? "" : "s"}</span>
        <span className="d">Its last price was carried forward over the gap.</span>
        <span className="when">{fd(e.date)}{d.to && d.to !== e.date ? ` \u2013 ${fd(String(d.to))}` : ""}</span>
      </li>
    );
  }
  if (e.kind === "late_start") {
    return (
      <li className="event">
        <Icon name="info-circle" />
        <span className="t">{sym} started trading after your start</span>
        <span className="d">Its share waited in cash until its first trading day.</span>
        <span className="when">First trade {fd(e.date)}</span>
      </li>
    );
  }
  return (
    <li className="event">
      <Icon name="warning-triangle" />
      <span className="t">{e.kind === "order_rejected" ? <>An order for {sym} was skipped</> : "Some orders could not be filled"}</span>
      <span className="d">{String(d.reason ?? "The run ended before they could fill.")}</span>
      <span className="when">{fd(e.date)}</span>
    </li>
  );
}

export function Results({ result, meta, log, setLog }: { result: RunResult; meta: Meta | null; log: boolean; setLog: (v: boolean) => void }) {
  const [cursor, setCursor] = useState<number | null>(null);
  const [sort, setSort] = useState<"contrib" | "ret" | "w">("contrib");
  const p = result.stats.portfolio, b = result.stats.benchmark;
  const n = result.series.dates.length;
  const bench = result.benchmark.symbol;
  const amount = result.params.amount;
  const beat = p.total_return - b.total_return;
  const strat = strategyLabel(meta, result.params.strategy.key, result.params.strategy.params);
  const k = cursor ?? n - 1;
  const live = cursor != null;
  const chart = useMemo(() => ({
    dates: result.series.dates, portfolio: result.series.portfolio, benchmark: result.series.benchmark,
    drawdown: result.series.drawdown, troughDate: p.max_drawdown.trough_date, events: result.events,
  }), [result, p.max_drawdown.trough_date]);

  const rows = useMemo(() => {
    const c = [...result.holdings];
    c.sort((x, y) => sort === "contrib" ? y.contribution_pp - x.contribution_pp : sort === "ret" ? (y.return ?? -9) - (x.return ?? -9) : y.weight - x.weight);
    return c;
  }, [result.holdings, sort]);
  const maxC = Math.max(0.0001, ...result.holdings.map((h) => Math.abs(h.contribution_pp)));
  const holdingsValue = result.holdings.reduce((s, h) => s + h.end_value, 0);
  const cash = p.end_value - holdingsValue;
  const dd = p.max_drawdown, bdd = b.max_drawdown;
  const ddNow = result.series.drawdown[k];
  const sortTh = (key: typeof sort, label: string, wide = false) => (
    <th className={wide ? "col-wide" : undefined} aria-sort={sort === key ? "descending" : undefined}>
      <button onClick={() => setSort(key)}>{label}{sort === key && <Icon name="nav-arrow-down" size={16} />}</button>
    </th>
  );

  return (
    <>
      <div className="headline">
        <p className="meta">{joinMeta([usd(amount), `${fd(result.range.from)} → ${fd(result.range.to)}`])}</p>
        <p className="big">{usd(p.end_value)}</p>
        <p className="delta"><span className={cls(p.total_return)}>{pct(p.total_return)}</span><span className="vs">{bench} {pct(b.total_return)}</span></p>
        <p className="verdict">
          {beat >= 0 ? `Beat ${bench} by ${(beat * 100).toFixed(1)} points` : `Trailed ${bench} by ${Math.abs(beat * 100).toFixed(1)} points`}
          , with a deepest fall of {pctU(dd.depth)}. {strat}, {result.holdings.length} holding{result.holdings.length === 1 ? "" : "s"}.
        </p>
      </div>

      <section className="chart-block" aria-label={`Growth of ${usd(amount)}`}>
        <div className="chart-top">
          <div className="readout">
            <span className={`date${live ? " live" : ""}`}>{live ? fd(result.series.dates[k]) : joinMeta(["End", fd(result.series.dates[k])])}</span>
            <div className="legend">
              <span className="item"><span className="swatch" /><span className="lbl">Portfolio</span>{usd(result.series.portfolio[k])} <span className={cls(result.series.portfolio[k] / amount - 1)}>{pct(result.series.portfolio[k] / amount - 1)}</span></span>
              <span className="item"><span className="swatch b" /><span className="lbl">{bench}</span>{usd(result.series.benchmark[k])} <span className="muted">{pct(result.series.benchmark[k] / amount - 1)}</span></span>
            </div>
          </div>
          <div className="seg small" role="radiogroup" aria-label="Scale">
            <button role="radio" aria-checked={!log} onClick={() => setLog(false)}>Lin</button>
            <button role="radio" aria-checked={log} onClick={() => setLog(true)}>Log</button>
          </div>
        </div>
        <EquityChart data={chart} log={log} cursor={cursor} setCursor={setCursor} label={`Equity curve of the portfolio against ${bench}`} />
        <div className="dd-head"><h2>Drawdown</h2><span className="now"><span className={ddNow < 0 ? "neg" : "muted"}>{ddNow < -0.0005 ? pctU(ddNow) + " from high" : "At a high"}</span></span></div>
        <DrawdownChart data={chart} cursor={cursor} setCursor={setCursor} />
        <p className="chart-hint">Drag across either chart to read a date.</p>
      </section>

      <div className="stats">
        <div className="stat"><span className="k">Total return</span><span className={`v ${cls(p.total_return)}`}>{pct(p.total_return)}</span><span className="c">{bench} {pct(b.total_return)}</span></div>
        <div className="stat"><span className="k">CAGR</span><span className="v">{p.years < 1 || p.cagr == null ? "\u2014" : pct(p.cagr)}</span><span className="c">{p.years < 1 || p.cagr == null ? "Under a year" : `${bench} ${pct(b.cagr)}`}</span></div>
        <div className="stat"><span className="k">Volatility</span><span className="v">{pctU(p.volatility)}</span><span className="c">{bench} {pctU(b.volatility)}</span></div>
        <div className="stat"><span className="k">Sharpe</span><span className="v">{p.sharpe == null ? "\u2014" : p.sharpe.toFixed(2)}</span><span className="c">{bench} {b.sharpe == null ? "\u2014" : b.sharpe.toFixed(2)}</span></div>
        <div className="stat wide">
          <span className="k">Max drawdown</span>
          <div className="row"><span className="v neg">{pctU(dd.depth)}</span><span className="c">{bench} {pctU(bdd.depth)}</span></div>
          <span className="when">{fd(dd.peak_date)} → {fd(dd.trough_date)}</span>
          <span className="c">{dd.recovery_date ? `Recovered ${fd(dd.recovery_date)}, ${num(dd.sessions_to_recovery ?? 0)} sessions later` : dd.depth < 0 ? "Not recovered by the end" : "No fall in this period"}</span>
        </div>
      </div>

      <div className="results-lower">
        <section className="ev-sec">
          <div className="contrib-head"><h2 className="h">Events</h2><span className="count">{result.events.length}</span></div>
          {result.events.length ? (
            <ul className="events" style={{ listStyle: "none", padding: 0, marginTop: "var(--space-3)" }}>
              {result.events.map((e, i) => <EventItem key={i} e={e} strategy={result.params.strategy.key} />)}
            </ul>
          ) : <p className="help" style={{ marginTop: "var(--space-3)" }}>Nothing unusual: no delistings or missing data in this run.</p>}
        </section>
        <section className="contrib-sec">
          <div className="contrib-head"><h2 className="h">What drove it</h2></div>
          <table className="contrib">
            <thead><tr><th>Holding</th>{sortTh("w", "Weight", true)}{sortTh("ret", "Return", true)}<th className="col-wide">End value</th>{sortTh("contrib", "Contribution")}</tr></thead>
            <tbody>
              {rows.map((h) => (
                <tr key={h.id}>
                  <td>
                    <span className="sym">{h.symbol}{h.delisted && <> <span className="tag tag-delisted">Delisted</span></>}</span>
                    <span className="nm">{h.name ?? ""}</span>
                  </td>
                  <td className="col-wide">{h.weight.toFixed(h.weight % 1 ? 2 : 0)}%</td>
                  <td className={`col-wide ${h.return == null ? "" : cls(h.return)}`}>{pct(h.return)}</td>
                  <td className="col-wide">{usd(h.end_value)}</td>
                  <td>
                    <span className={cls(h.contribution_pp)}>{pp(h.contribution_pp)}</span>
                    <span className="sub phone-sub">{joinMeta([`${h.weight.toFixed(h.weight % 1 ? 2 : 0)}%`, pct(h.return)])}</span>
                    <span className={`cbar ${h.contribution_pp < 0 ? "neg" : ""}`} style={{ width: Math.max(4, (Math.abs(h.contribution_pp) / maxC) * 96) }} />
                  </td>
                </tr>
              ))}
              {cash > 1 && <tr><td><span className="sym">Cash</span><span className="nm">Uninvested</span></td><td className="col-wide" /><td className="col-wide" /><td className="col-wide">{usd(cash)}</td><td><span className="muted">{"\u2014"}</span></td></tr>}
            </tbody>
            <tfoot><tr><td>Total</td><td className="col-wide">100%</td><td className="col-wide" /><td className="col-wide">{usd(p.end_value)}</td><td>{pp(p.total_return * 100)}</td></tr></tfoot>
          </table>
        </section>
      </div>

      <div className="footnote">
        {result.assumptions.map((a) => <p key={a}>{a}</p>)}
        <p>Historical simulation, not a forecast. Data through {fd(result.meta.last_session)}. Ran in {num(result.meta.elapsed_ms)} ms.</p>
      </div>
    </>
  );
}
