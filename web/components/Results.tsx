"use client";
import { useMemo, useState } from "react";
import type { Meta, RunResult, RunEvent } from "@/lib/types";
import { cls, fd, num, pct, pp, price, usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { Icon } from "./Icon";
import { ChartBlock, Headline, StatsGrid } from "./ResultParts";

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
  const [sort, setSort] = useState<"contrib" | "ret" | "w">("contrib");
  const p = result.stats.portfolio, b = result.stats.benchmark;
  const bench = result.benchmark.symbol;
  const amount = result.params.amount;
  const strat = strategyLabel(meta, result.params.strategy.key, result.params.strategy.params);

  const rows = useMemo(() => {
    const c = [...result.holdings];
    c.sort((x, y) => sort === "contrib" ? y.contribution_pp - x.contribution_pp : sort === "ret" ? (y.return ?? -9) - (x.return ?? -9) : y.weight - x.weight);
    return c;
  }, [result.holdings, sort]);
  const maxC = Math.max(0.0001, ...result.holdings.map((h) => Math.abs(h.contribution_pp)));
  const holdingsValue = result.holdings.reduce((s, h) => s + h.end_value, 0);
  const cash = p.end_value - holdingsValue;
  const sortTh = (key: typeof sort, label: string, wide = false) => (
    <th className={wide ? "col-wide" : undefined} aria-sort={sort === key ? "descending" : undefined}>
      <button onClick={() => setSort(key)}>{label}{sort === key && <Icon name="nav-arrow-down" size={16} />}</button>
    </th>
  );

  return (
    <>
      <Headline amount={amount} from={result.range.from} to={result.range.to} p={p} b={b} bench={bench}
        tail={`${strat}, ${result.holdings.length} holding${result.holdings.length === 1 ? "" : "s"}.`} />
      <ChartBlock amount={amount} series={result.series} p={p} bench={bench} seriesLabel="Portfolio" events={result.events} hint log={log} setLog={setLog}
        chartLabel={`Equity curve of the portfolio against ${bench}`} />
      <StatsGrid p={p} b={b} bench={bench} />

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
