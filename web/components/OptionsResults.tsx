import type { ReactNode } from "react";
import type { OptionsResult, OptionsStrategy } from "@/lib/options";
import { ChartBlock, Headline, StatsGrid } from "./ResultParts";

const BENCH = "SPY";

/** One strategy over one period: the simulator's headline, charts and stats, then the strategy's settings, then Start paper trading (the block passed in `start`). */
export function OptionsResults({ result, strategy, log, setLog, start }: { result: OptionsResult; strategy: OptionsStrategy; log: boolean; setLog: (v: boolean) => void; start?: ReactNode }) {
  const p = result.stats.portfolio, b = result.stats.benchmark;
  return (
    <>
      <Headline amount={result.amount} from={result.range.from} to={result.range.to} p={p} b={b} bench={BENCH} />
      <ChartBlock key={`${result.strategy.key}|${result.period.id}`} amount={result.amount} series={result.series} p={p} bench={BENCH} seriesLabel="Strategy" events={[]} hint={false} benchDrawdown log={log} setLog={setLog}
        chartLabel={`Growth of the strategy against ${BENCH}`} />
      <StatsGrid p={p} b={b} bench={BENCH} minYears={0.95} />
      {strategy.params.length > 0 && (
        <section className="settings-sec">
          <div className="contrib-head"><h2 className="h">Settings</h2></div>
          <dl className="facts">
            {strategy.params.map((x) => <div className="fact" key={x.key}><dt>{x.label}</dt><dd>{x.value}</dd></div>)}
          </dl>
        </section>
      )}
      {start}
    </>
  );
}
