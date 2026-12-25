/** The Trend view's maths: simple moving averages of the closes the page already holds, the trend state of a market, and the two lengths the user tunes
 *  (their limits, the square-root slider scale, the presets, what is remembered). No fetch happens when a length changes: everything here is computed
 *  in the browser. Spec: design-v2/spec.md sections 7 and 8. */

export type Lengths = { s: number; l: number };
export type Trend = "up" | "flat" | "down";

export const SHORTEST = 2;                          // the shortest short average: two closes
export const DEFAULT_LENGTHS: Lengths = { s: 20, l: 50 };
/** A series shorter than this is new to the data and does not set the longest length offered. */
export const MIN_SERIES = 60;
export const STORAGE_KEY = "mich.futures.lengths";
export const PRESETS: readonly (readonly [number, number])[] = [[10, 30], [20, 50], [50, 200]];
export const SLIDER_MAX = 1000;

/** The longest average offered: the fewest closes any listed market holds, leaving out series under MIN_SERIES (a market new to the data).
 *  It grows as closes are added. With no series long enough it is MIN_SERIES. */
export function lengthMax(counts: number[]): number {
  const long = counts.filter((n) => n >= MIN_SERIES);
  return long.length ? Math.min(...long) : MIN_SERIES;
}

/** Do these lengths fit the limits? Short runs from 2 to long - 1, long from short + 1 to the maximum, both whole numbers. */
export function fits(l: Lengths, max: number): boolean {
  return Number.isInteger(l.s) && Number.isInteger(l.l) && l.s >= SHORTEST && l.l > l.s && l.l <= max;
}

/** What is saved: "20,50". */
export const formatLengths = (l: Lengths) => `${l.s},${l.l}`;
/** What was saved, if it still fits (a value that no longer fits is dropped, not bent); null for anything else. */
export function parseLengths(text: string | null | undefined, max: number): Lengths | null {
  if (typeof text !== "string" || !/^\d{1,4},\d{1,4}$/.test(text)) return null;
  const [s, l] = text.split(",").map(Number);
  return fits({ s, l }, max) ? { s, l } : null;
}
/** The remembered lengths, else the defaults. `read` is localStorage.getItem (it can throw: private mode). */
export function initialLengths(read: (key: string) => string | null, max: number): Lengths {
  let saved: string | null = null;
  try { saved = read(STORAGE_KEY); } catch { /* private mode: no memory */ }
  return parseLengths(saved, max) ?? (fits(DEFAULT_LENGTHS, max) ? DEFAULT_LENGTHS : { s: SHORTEST, l: Math.max(SHORTEST + 1, max) });
}

/** One length set to `v` (rounded) inside its limits: short between 2 and long - 1, long between short + 1 and the maximum. */
export function setLength(cur: Lengths, key: "s" | "l", v: number, max: number): Lengths {
  const n = Math.round(Number.isFinite(v) ? v : cur[key]);
  return key === "s" ? { s: Math.max(SHORTEST, Math.min(cur.l - 1, n)), l: cur.l } : { s: cur.s, l: Math.max(cur.s + 1, Math.min(max, n)) };
}
/** The lowest and highest value a length can take now. */
export const limits = (cur: Lengths, key: "s" | "l", max: number) => (key === "s" ? { lo: SHORTEST, hi: cur.l - 1 } : { lo: cur.s + 1, hi: max });
/** The presets whose long length fits. */
export const presetsFor = (max: number) => PRESETS.filter(([, l]) => l <= max);

/** Slider position (0..SLIDER_MAX) of a length, on a square-root scale: short lengths get most of the track (20 sits at 27%, 50 at 44%, 200 at 89% of 249). */
export const position = (n: number, max: number) => Math.round(Math.sqrt(Math.max(0, n - SHORTEST) / Math.max(1, max - SHORTEST)) * SLIDER_MAX);
/** The length at a slider position (the inverse of `position`, rounded to whole days). */
export const valueAt = (p: number, max: number) => Math.round(SHORTEST + (Math.min(SLIDER_MAX, Math.max(0, p)) / SLIDER_MAX) ** 2 * (max - SHORTEST));

/** The simple moving average of every close: the mean of the last `n` closes up to it, null until `n` closes exist. */
export function sma(close: number[], n: number): (number | null)[] {
  const out: (number | null)[] = [];
  let sum = 0;
  for (let i = 0; i < close.length; i++) {
    sum += close[i];
    if (i >= n) sum -= close[i - n];
    out.push(n >= 1 && i >= n - 1 ? sum / n : null);
  }
  return out;
}
/** The newest simple moving average (null with fewer than `n` closes). */
export function lastAverage(close: number[], n: number): number | null {
  if (n < 1 || close.length < n) return null;
  let sum = 0;
  for (let i = close.length - n; i < close.length; i++) sum += close[i];
  return sum / n;
}

export interface TrendRead {
  /** up: close > short average > long average; down: close < short < long; flat: anything else; null: fewer closes than the long length */
  state: Trend | null;
  close: number | null; a: number | null; b: number | null;
  /** the close against the short / long average, in percent: (close / average - 1) * 100 (null with fewer closes than the length) */
  da: number | null; db: number | null;
  /** the short average against the long, in percent */
  ab: number | null;
  n: number;
}
export function trendOf(close: number[] | undefined, l: Lengths): TrendRead {
  const n = close?.length ?? 0;
  if (!close || !n) return { state: null, close: null, a: null, b: null, da: null, db: null, ab: null, n: 0 };
  const c = close[n - 1], a = lastAverage(close, l.s), b = lastAverage(close, l.l);
  const state: Trend | null = a == null || b == null ? null : c > a && a > b ? "up" : c < a && a < b ? "down" : "flat";
  return { state, close: c, a, b, da: a == null ? null : (c / a - 1) * 100, db: b == null ? null : (c / b - 1) * 100, ab: a == null || b == null ? null : (a / b - 1) * 100, n };
}

export type Tally = { up: number; flat: number; down: number };
/** How many of these markets are up, flat and down (a market with no trend state is not counted). */
export function tally(states: (Trend | null)[]): Tally {
  const t = { up: 0, flat: 0, down: 0 };
  for (const s of states) if (s) t[s]++;
  return t;
}
