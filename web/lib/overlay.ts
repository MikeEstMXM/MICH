import type { OptionsMeta, OptionsResult, OptionsStrategy } from "./options";
import { mineOf } from "./options";
import type { Bounds, Sym } from "./symbols";
import { strategySym, SYMS } from "./symbols";
import type { Overlay } from "./types";

const DAY = 86_400_000;
const daysApart = (x: string, y: string) => Math.abs(Date.parse(x + "T00:00:00Z") - Date.parse(y + "T00:00:00Z")) / DAY;
/** How far apart the two indexes' first (and last) sessions of one run may be: each vendor file has its own holes, so one index can lack the day the other starts on. */
export const EDGE_DAYS = 7;

/** `other` as a third line on `base`'s charts, or null when it cannot be placed on them (the stats would not compare). Both are scaled to the same amount at the first
 *  session, so the lines start together.
 *  The same index: the two must cover exactly the same sessions. Another index (SPY on a QQQ run): its sessions differ by a few days, so it is placed on the run's dates by
 *  carrying its last value over a day it has no session (and its first value back over a missing first day); its first and last session must be within a week of the run's. */
export function alignOverlay(base: OptionsResult, other: OptionsResult, label: string, crossIndex = false): Overlay | null {
  const a = base.series.dates, b = other.series.dates;
  if (other.series.portfolio.some((v) => !Number.isFinite(v)) || !a.length || !b.length) return null;
  if (a.length === b.length && a.every((d, i) => d === b[i])) {
    const k = base.amount / other.series.portfolio[0];
    return { label, portfolio: other.series.portfolio.map((v) => v * k), drawdown: other.series.drawdown, stats: other.stats.portfolio };
  }
  if (!crossIndex || daysApart(a[0], b[0]) > EDGE_DAYS || daysApart(a[a.length - 1], b[b.length - 1]) > EDGE_DAYS) return null;
  const at = (arr: number[]) => { let j = 0; return a.map((d) => { while (j + 1 < b.length && b[j + 1] <= d) j++; return arr[j]; }); };
  const portfolio = at(other.series.portfolio), k = base.amount / portfolio[0];
  return { label, portfolio: portfolio.map((v) => v * k), drawdown: at(other.series.drawdown), stats: other.stats.portfolio };
}

/** Can a stored result stand in for a run over the same dates? */
export const sameRange = (a: OptionsResult, b: OptionsResult): boolean => a.range.from === b.range.from && a.range.to === b.range.to;

/** An index's buy and hold as a result of its own: the benchmark of a run on that index (its series, its stats), so it can be laid over another run like any strategy. */
export function benchmarkAsResult(r: OptionsResult): OptionsResult {
  return { ...r, series: { ...r.series, portfolio: r.series.benchmark, drawdown: r.series.benchmark_drawdown }, stats: { portfolio: r.stats.benchmark, benchmark: r.stats.benchmark } };
}

// ---- the overlay choices ---------------------------------------------------------------------------------------------------------------
/** `BH:SPY` is an index's buy and hold; any other key is a strategy of the options list. */
export const BH = "BH:";
export const bhKey = (sym: Sym) => `${BH}${sym}`;
export const bhSym = (key: string): Sym | null => (key.startsWith(BH) && SYMS.includes(key.slice(BH.length) as Sym) ? (key.slice(BH.length) as Sym) : null);

export interface OverlayItem {
  key: string; sym: Sym;
  /** the name on the legend: `Collar 95/110 \u00b7 SPY` on another index's run, `SPY` for its buy and hold */
  label: string;
  /** the option text */
  text: string; bh: boolean;
}
export interface OverlayGroup { label: string; items: OverlayItem[] }

/** The choices for a run on `sym` over `from`..`to`: this index's built-ins (SPY only today) and Mine, then one group per other index whose data covers those dates, labelled
 *  with its ticker: its buy and hold, its built-ins, its Mine. Another index's strategy carries its ticker so the closed select says what is overlaid. */
export function overlayGroups(meta: OptionsMeta, sym: Sym, from: string, to: string, bounds: Record<Sym, Bounds | null>): OverlayGroup[] {
  const item = (s: OptionsStrategy): OverlayItem => {
    const o = strategySym(s);
    const label = o === sym ? s.label : `${s.label} \u00b7 ${o}`;
    return { key: s.key, sym: o, label, text: label, bh: false };
  };
  const builtins = meta.strategies.filter((s) => !s.mine), mine = mineOf(meta);
  const groups: OverlayGroup[] = [];
  const own = builtins.filter((s) => strategySym(s) === sym).map(item);
  if (own.length) groups.push({ label: "Strategies", items: own });
  const myOwn = mine.filter((s) => strategySym(s) === sym).map(item);
  if (myOwn.length) groups.push({ label: "Mine", items: myOwn });
  for (const o of SYMS) {
    const b = bounds[o];
    if (o === sym || !b || b.min > from || b.max < to) continue;
    const items: OverlayItem[] = [{ key: bhKey(o), sym: o, label: o, text: `${o} buy and hold`, bh: true },
      ...builtins.filter((s) => strategySym(s) === o).map(item), ...mine.filter((s) => strategySym(s) === o).map(item)];
    groups.push({ label: o, items });
  }
  return groups;
}

export const findItem = (groups: OverlayGroup[], key: string): OverlayItem | undefined => groups.flatMap((g) => g.items).find((i) => i.key === key);

/** Can this choice be laid over a run of `run.from`..`run.to`? Buy and hold and a saved strategy can always be run over the dates; a built-in with a template too; any other
 *  built-in only from its stored result for the run's standard period, and only when that period is exactly the run's dates. */
export function canOverlay(meta: OptionsMeta, key: string, run: { periodId: string | null; from: string; to: string }, builtinSpecs: Record<string, unknown>): boolean {
  if (bhSym(key)) return true;
  const s = meta.strategies.find((x) => x.key === key);
  if (!s) return false;
  if (s.mine || builtinSpecs[key]) return true;
  const p = run.periodId ? meta.periods.find((x) => x.id === run.periodId) : undefined;
  return !!p && p.from === run.from && p.to === run.to && meta.results.some((r) => r.strategy === key && r.period === p.id);
}
