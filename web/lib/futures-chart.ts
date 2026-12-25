import { day, monthName, num, parts } from "./futures";

/** The futures charts' ticks and labels. Pure: the components pass in widths and series and draw what comes back. Spec: design-v2/spec.md section 10. */

const DAY = 864e5;
const time = (iso: string) => Date.parse(iso + "T00:00:00Z");

/** A round gridline step that gives about `n` lines over a range. */
export function niceStep(range: number, n: number): number {
  const raw = range / n || 1, e = 10 ** Math.floor(Math.log10(raw)), f = raw / e;
  return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * e;
}
/** The gridlines between lo and hi on multiples of `step`. */
export function gridlines(lo: number, hi: number, step: number): number[] {
  const out: number[] = [];
  if (!(step > 0) || !Number.isFinite(step) || !Number.isFinite(lo) || !Number.isFinite(hi)) return out;
  const first = Math.ceil(lo / step - 1e-9);
  // by index, never by adding the step to a running total: a step smaller than the number's own float spacing would never advance
  for (let i = 0; i <= 50; i++) {
    const v = (first + i) * step;
    if (v > hi + 1e-9) break;
    out.push(+v.toPrecision(12));
  }
  return out;
}
/** A gridline's label: as many decimals as the step needs (never more than the market's own); 10,000 and up with steps of 100 or more as 12.5k / 30k. */
export function yLabel(v: number, dp: number, step: number): string {
  if (Math.abs(v) >= 10000 && step >= 100) return (v < 0 ? "\u2212" : "") + Math.abs(v / 1000).toLocaleString("en-US", { maximumFractionDigits: step >= 1000 ? 0 : 1 }) + "k";
  return num(v, Math.min(dp, Math.max(0, -Math.floor(Math.log10(step) + 1e-9))));
}

/** x labels for a series of dates in a chart `width` px wide (about one label per 84 px), as [index, text]:
 *  up to 70 days the first session of each week (`7 Dec`); up to 550 days months (`Apr`, January shows its year), thinned to quarters when crowded;
 *  longer spans years, stepped 1, 2, 5 or 10 to fit. The first point never has a label. */
export function xTicks(dates: string[], width: number): [number, string][] {
  const n = dates.length, max = Math.max(2, Math.floor(width / 84));
  if (n < 2) return [];
  const span = (time(dates[n - 1]) - time(dates[0])) / DAY;
  const pick = (key: (s: string) => string | number, label: (s: string) => string) => {
    const out: [number, string][] = [];
    let prev: string | number | null = null;
    dates.forEach((s, i) => { const k = key(s); if (k !== prev) { if (prev !== null) out.push([i, label(s)]); prev = k; } });
    return out;
  };
  const thin = (arr: [number, string][]) => {
    if (arr.length <= max) return arr;
    const step = Math.ceil(arr.length / max);
    return arr.filter((_, i) => (arr.length - 1 - i) % step === 0);
  };
  if (span <= 70) return thin(pick((s) => Math.floor((time(s) / DAY + 3) / 7), (s) => day(s)));
  if (span <= 550) {
    const t = pick((s) => s.slice(0, 7), (s) => (parts(s).m === 0 ? String(parts(s).y) : monthName(parts(s).m)));
    return t.length <= max ? t : thin(t.filter(([i]) => parts(dates[i]).m % 3 === 0));
  }
  const yrs = pick((s) => s.slice(0, 4), (s) => s.slice(0, 4));
  for (const st of [1, 2, 5, 10]) {
    const t = yrs.filter(([, l]) => Number(l) % st === 0);
    if (t.length <= max) return t;
  }
  return thin(yrs);
}

/** The price-by-expiry curve's x labels: the years (the January positions), thinned to fit; a curve within one year shows months. Returns [expiry month, text]. */
export function curveLabels(expiries: string[], width: number): [string, string][] {
  const years = [...new Set(expiries.map((e) => e.slice(0, 4)))];
  let labels: [string, string][] = years.length >= 2
    ? years.slice(1).map((y): [string, string] => [`${y}-01`, y])
    : expiries.filter((_, i) => i % Math.ceil(expiries.length / 4) === 0).map((e): [string, string] => [e, monthName(Number(e.slice(5)) - 1)]);
  const max = Math.max(2, Math.floor(width / 64));
  if (labels.length > max) { const s = Math.ceil(labels.length / max); labels = labels.filter((_, i) => i % s === 0); }
  return labels;
}
/** Months since year 0, to place an expiry on the curve's time axis. */
export const monthIndex = (ym: string) => { const [y, m] = ym.split("-").map(Number); return y * 12 + m - 1; };
