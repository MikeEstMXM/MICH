import type { ReactNode } from "react";
import type { OptionsResult, OptionsStrategy } from "@/lib/options";
import { benchName } from "@/lib/options";
import { ChartBlock, Headline, StatsGrid } from "./ResultParts";

/** What a saved strategy shows under Settings: its sentence, its facts, and the way back into the composer. */
export interface MineSettings { id: string; sentence: string; facts: [string, string][] }

/** One strategy over one period: the simulator's headline, charts and stats, then the strategy's settings, then Start paper trading (the block passed in `start`).
 *  A saved strategy (`mine`) gets Edit, its sentence and its own facts instead of the built-in's parameter list, and no Start block. */
export function OptionsResults({ result, strategy, log, setLog, start, mine }: { result: OptionsResult; strategy: OptionsStrategy; log: boolean; setLog: (v: boolean) => void; start?: ReactNode; mine?: MineSettings | null }) {
  const p = result.stats.portfolio, b = result.stats.benchmark, bench = benchName(result);
  return (
    <>
      <Headline amount={result.amount} from={result.range.from} to={result.range.to} p={p} b={b} bench={bench} />
      <ChartBlock key={`${result.strategy.key}|${result.period.id}`} amount={result.amount} series={result.series} p={p} bench={bench} seriesLabel="Strategy" events={[]} hint={false} benchDrawdown log={log} setLog={setLog}
        chartLabel={`Growth of the strategy against ${bench}`} />
      <StatsGrid p={p} b={b} bench={bench} minYears={0.95} />
      {mine ? (
        <section className="settings-sec mine">
          <div className="contrib-head"><h2 className="h">Settings</h2><a className="text-btn" href={`/options/compose?id=${mine.id}`}>Edit</a></div>
          <p className="cmp-sentence">{mine.sentence}</p>
          <dl className="facts">
            {mine.facts.map(([k, v]) => <div className="fact" key={k + v}><dt>{k}</dt><dd>{v}</dd></div>)}
          </dl>
        </section>
      ) : strategy.params.length > 0 && (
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
