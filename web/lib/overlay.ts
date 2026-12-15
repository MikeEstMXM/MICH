import type { OptionsResult } from "./options";
import type { Overlay } from "./types";

/** `other` as a third line on `base`'s charts, or null when it does not cover exactly the same sessions (the stats would not compare).
 *  Both are scaled to the same amount at the first session, so the lines start together. */
export function alignOverlay(base: OptionsResult, other: OptionsResult, label: string): Overlay | null {
  const a = base.series.dates, b = other.series.dates;
  if (a.length !== b.length || a[0] !== b[0] || a[a.length - 1] !== b[b.length - 1]) return null;
  if (a.some((d, i) => d !== b[i]) || other.series.portfolio.some((v) => !Number.isFinite(v))) return null;
  const k = base.amount / other.series.portfolio[0];
  return { label, portfolio: other.series.portfolio.map((v) => v * k), drawdown: other.series.drawdown, stats: other.stats.portfolio };
}
