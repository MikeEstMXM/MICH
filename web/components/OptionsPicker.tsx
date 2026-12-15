import type { OptionsMeta, OptionsStrategy, Selection } from "@/lib/options";
import { builtinsOf, hasResult, mineOf } from "@/lib/options";
import { periodLabel, strategySym } from "@/lib/symbols";
import { pct, pctU } from "@/lib/format";
import { codeLine } from "@/lib/meta";

const DASH = "\u2014";

/** The page's own index data window (`null` = the SPY-wide one): the chips are labelled for the strategy on the page, which is the index the numbers are for. */
function pageBounds(meta: OptionsMeta, sel: Selection): { min: string; max: string } | null {
  const strategy = meta.strategies.find((x) => x.key === sel.s);
  const b = strategy ? meta.composer?.symbols?.[strategySym(strategy)] : undefined;
  return b && b.available && b.date_min ? { min: b.date_min, max: b.date_max ?? "" } : null;
}

/** A period's label for the strategy on the page: a QQQ strategy's `2010-2023` reads `2012\u201323`, the span it actually ran. Also the picker sheet's column head on a phone. */
export const pageChipLabel = (meta: OptionsMeta, sel: Selection, id: string): string => periodLabel(id, pageBounds(meta, sel));

/** The period switch: one radio per period in the manifest; a period with no result for this strategy is disabled. The chips keep their ids (saved strategies' pre-runs and the
 *  picker's columns line up by them) and are labelled for the strategy on the page. */
export function PeriodSwitch({ meta, sel, onPick }: { meta: OptionsMeta; sel: Selection; onPick: (p: string) => void }) {
  return (
    <div className="seg period-seg" role="radiogroup" aria-label="Period">
      {meta.periods.map((p) => (
        <button key={p.id} role="radio" aria-checked={p.id === sel.p} disabled={!hasResult(meta, sel.s, p.id)} onClick={() => onPick(p.id)}>{pageChipLabel(meta, sel, p.id)}</button>
      ))}
    </div>
  );
}

/** Every strategy with its CAGR and deepest fall for the chosen period, in manifest order, SPY last. This is the comparison.
 *  Saved strategies (composer) come first as their own group, newest first, with their code line under the name; a period still
 *  being run for one reads as a dash. Used inside the phone sheet and as the desktop left column. */
export function StrategyList({ meta, sel, firstColumn, onPick }: { meta: OptionsMeta; sel: Selection; firstColumn: string; onPick: (s: string) => void }) {
  const sum = meta.summary[sel.p] ?? {};
  // The chips are labelled for the strategy on the page (a QQQ strategy's `2010-2023` reads `2012\u201323`). A row on an index whose data starts earlier ran the longer span under that
  // chip id, so its own numbers would sit under a label that is not theirs: on that page it shows the same strategy re-run over the page index's window (`meta.matched`, pre-run by the API;
  // a dash only until that run is done). The other direction, a QQQ row under an SPY page's chip, is shown as it is: its own numbers.
  const start = (s?: OptionsStrategy) => meta.composer?.symbols?.[s ? strategySym(s) : "SPY"]?.date_min ?? null;
  const page = meta.strategies.find((x) => x.key === sel.s);
  const pageStart = start(page), pageSym = page ? strategySym(page) : "SPY";
  const chipFrom = meta.periods.find((p) => p.id === sel.p)?.from ?? null;
  const longer = (s?: OptionsStrategy) => { const own = start(s); return !!pageStart && !!own && !!chipFrom && own < pageStart && chipFrom < pageStart; };
  const cells = (key: string, ok: boolean, s?: OptionsStrategy) => {
    const v = longer(s) ? meta.matched?.[pageSym]?.[sel.p]?.[key] : ok ? sum[key] : undefined;
    return [<span className="n" key="c">{v ? pct(v.cagr) : DASH}</span>, <span className="n dd" key="d">{v ? pctU(v.max_dd) : DASH}</span>];
  };
  const row = (s: OptionsStrategy) => (
    <li key={s.key}>
      <button className="strat-row" aria-current={s.key === sel.s ? "true" : undefined} onClick={() => onPick(s.key)}>
        <span className="who"><span className="nm">{s.label}</span><span className="code">{s.mine ? codeLine(s.code_line ?? "") : s.key}</span></span>
        {cells(s.key, hasResult(meta, s.key, sel.p), s)}
      </button>
    </li>
  );
  const mine = mineOf(meta);
  return (
    <>
      {mine.length > 0 && (
        <>
          <div className="strat-cols"><span>Mine</span><span>CAGR</span><span>Max DD</span></div>
          <ul className="strat-list mine">{mine.map(row)}</ul>
        </>
      )}
      <div className="strat-cols"><span>{firstColumn}</span><span>CAGR</span><span>Max DD</span></div>
      <ul className="strat-list">
        {builtinsOf(meta).map(row)}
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
