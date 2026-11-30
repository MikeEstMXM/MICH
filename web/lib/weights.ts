import type { Holding } from "./types";

export const totalWeight = (hs: Holding[]): number => hs.reduce((s, h) => s + (Number.isFinite(h.weight) ? h.weight : 0), 0);

/** Splits 100 into 2-dp weights; the rounding remainder goes on the first holding (3 -> 33.34 / 33.33 / 33.33). */
export function equalise(hs: Holding[]): Holding[] {
  const n = hs.length;
  if (!n) return hs;
  const base = Math.floor(10000 / n) / 100;
  return hs.map((h, i) => ({ ...h, weight: i === 0 ? Math.round((100 - base * (n - 1)) * 100) / 100 : base }));
}

/** True when all weights are equal and add up to 100, so adding a stock should re-equalise. */
export function isEqualWeighted(hs: Holding[]): boolean {
  if (!hs.length) return false;
  return hs.every((h) => Math.abs(h.weight - hs[0].weight) < 0.02) && Math.abs(totalWeight(hs) - 100) < 0.01;
}

export const weightsOff = (hs: Holding[]): boolean => hs.length > 0 && Math.abs(totalWeight(hs) - 100) > 0.005;
