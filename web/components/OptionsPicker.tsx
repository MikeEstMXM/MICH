import type { OptionsMeta, Selection } from "@/lib/options";
import { hasResult, shortPeriod } from "@/lib/options";
import { pct, pctU } from "@/lib/format";

const DASH = "\u2014";

/** The period switch: one radio per period in the manifest; a period with no result for this strategy is disabled. */
export function PeriodSwitch({ meta, sel, onPick }: { meta: OptionsMeta; sel: Selection; onPick: (p: string) => void }) {
  return (
    <div className="seg period-seg" role="radiogroup" aria-label="Period">
      {meta.periods.map((p) => (
        <button key={p.id} role="radio" aria-checked={p.id === sel.p} disabled={!hasResult(meta, sel.s, p.id)} onClick={() => onPick(p.id)}>{shortPeriod(p.id)}</button>
      ))}
    </div>
  );
}

/** Every strategy with its CAGR and deepest fall for the chosen period, in manifest order, SPY last. This is the comparison.
 *  Used inside the phone sheet and as the desktop left column. */
export function StrategyList({ meta, sel, firstColumn, onPick }: { meta: OptionsMeta; sel: Selection; firstColumn: string; onPick: (s: string) => void }) {
  const sum = meta.summary[sel.p] ?? {};
  const cells = (key: string, ok: boolean) => {
    const v = ok ? sum[key] : undefined;
    return [<span className="n" key="c">{v ? pct(v.cagr) : DASH}</span>, <span className="n dd" key="d">{v ? pctU(v.max_dd) : DASH}</span>];
  };
  return (
    <>
      <div className="strat-cols"><span>{firstColumn}</span><span>CAGR</span><span>Max DD</span></div>
      <ul className="strat-list">
        {meta.strategies.map((s) => (
          <li key={s.key}>
            <button className="strat-row" aria-current={s.key === sel.s ? "true" : undefined} onClick={() => onPick(s.key)}>
              <span className="who"><span className="nm">{s.label}</span><span className="code">{s.key}</span></span>
              {cells(s.key, hasResult(meta, s.key, sel.p))}
            </button>
          </li>
        ))}
        <li>
          <div className="strat-row bench">
            <span className="who"><span className="nm">{meta.benchmark.label}</span><span className="code">{meta.benchmark.key}</span></span>
            {cells(meta.benchmark.key, true)}
          </div>
        </li>
      </ul>
    </>
  );
}
