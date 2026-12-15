import type { OptionsMeta, OptionsPeriod } from "./options";

/** The composer's index: the one symbol a strategy holds and trades options on (spec.underlying). SPY is what every strategy was before QQQ. */
export type Sym = "SPY" | "QQQ";
export const SYMS: Sym[] = ["SPY", "QQQ"];
export const isSym = (x: unknown): x is Sym => x === "SPY" || x === "QQQ";
export const symOf = (s: { underlying?: Sym | null }): Sym => s.underlying ?? "SPY";
/** The index a listed strategy is on: a saved one says so; the built-ins are SPY's. */
export const strategySym = (s: { mine?: boolean; underlying?: string }): Sym => (s.mine && isSym(s.underlying) ? s.underlying : "SPY");

export interface Bounds { min: string; max: string }

/** The dates the index's options data covers, as the API reports them (`meta.composer.symbols`); the fallback is the SPY-wide limits. */
export function boundsOf(meta: Pick<OptionsMeta, "composer"> | null, sym: Sym, fallback: Bounds): Bounds {
  const b = meta?.composer?.symbols?.[sym];
  return b && b.available && b.date_min && b.date_max ? { min: b.date_min, max: b.date_max } : fallback;
}

/** The indexes the picker offers: those the API says it can run today, SPY first. */
export function offeredSyms(meta: Pick<OptionsMeta, "composer"> | null): Sym[] {
  const s = meta?.composer?.symbols;
  if (!s) return ["SPY"];
  return SYMS.filter((x) => s[x]?.available);
}

/** A standard period as this index can run it. The chip keeps its id (`2010-2023`: saved strategies' pre-runs and the picker's columns line up);
 *  one that starts before the index's data starts on the index's first day, and its label says so (`2012\u201323`). */
export interface Chip { id: string; label: string; from: string; to: string }
export function chipFor(p: OptionsPeriod, b: Bounds): Chip {
  const from = p.from < b.min ? b.min : p.from;
  const m = /^(\d{4})-(\d{4})$/.exec(p.id);
  const label = m ? `${from.slice(0, 4)}\u2013${m[2].slice(2)}` : p.id;
  return { id: p.id, label, from, to: p.to > b.max ? b.max : p.to };
}
/** `2010-2023` -> `2012\u201323` on an index whose data starts in 2012 (the label of a period id on its own, for the /options switch). */
export function periodLabel(id: string, b: Bounds | null): string {
  const m = /^(\d{4})-(\d{4})$/.exec(id);
  if (!m) return id;
  const y = b && b.min.slice(0, 4) > m[1] ? b.min.slice(0, 4) : m[1];
  return `${y}\u2013${m[2].slice(2)}`;
}

/** Custom dates moved into the index's data: From clamped up to its first day, To down to its last; null (back to the first chip) when nothing is left. */
export function clampDates(d: { from: string; to: string }, b: Bounds, minDays: number): { from: string; to: string } | null {
  const from = d.from < b.min ? b.min : d.from, to = d.to > b.max ? b.max : d.to;
  const days = (Date.parse(to + "T00:00:00Z") - Date.parse(from + "T00:00:00Z")) / 86_400_000;
  return from < to && days >= minDays ? { from, to } : null;
}

/** Every index's dates, or null for one the API cannot run today (SPY falls back to the SPY-wide limits if the API did not say). */
export function allBounds(meta: Pick<OptionsMeta, "composer"> | null, fallback: Bounds): Record<Sym, Bounds | null> {
  const out = {} as Record<Sym, Bounds | null>;
  for (const s of SYMS) {
    const b = meta?.composer?.symbols?.[s];
    out[s] = b && b.available && b.date_min && b.date_max ? { min: b.date_min, max: b.date_max } : s === "SPY" && !meta?.composer?.symbols ? fallback : null;
  }
  return out;
}
