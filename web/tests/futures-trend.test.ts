import { describe, expect, it } from "vitest";
import {
  DEFAULT_LENGTHS, fits, formatLengths, initialLengths, lastAverage, lengthMax, limits, MIN_SERIES, parseLengths, position, presetsFor, setLength, SHORTEST, SLIDER_MAX, sma, STORAGE_KEY,
  tally, trendOf, valueAt, type Lengths,
} from "../lib/futures-trend";
import { curveLabels, gridlines, niceStep, xTicks, yLabel } from "../lib/futures-chart";

const ramp = (n: number, from = 100, step = 1) => Array.from({ length: n }, (_, i) => from + i * step);
const near = (a: number | null, b: number, digits = 9) => { expect(a).not.toBeNull(); expect(a as number).toBeCloseTo(b, digits); };

describe("the average", () => {
  it("is the mean of the last n closes, and null until n closes exist", () => {
    expect(sma([1, 2, 3, 4, 5], 3)).toEqual([null, null, 2, 3, 4]);
    expect(sma([10, 20], 2)).toEqual([null, 15]);
    expect(sma([5], 1)).toEqual([5]);
    expect(sma([1, 2], 3)).toEqual([null, null]);
    expect(sma([], 3)).toEqual([]);
    expect(sma([1, 2, 3], 0)).toEqual([null, null, null]);    // a length of 0 is no average, not a divide by zero
  });
  it("matches a plain recomputation on every day of a long, uneven series", () => {
    const c = Array.from({ length: 400 }, (_, i) => 100 + Math.sin(i / 7) * 12 + (i % 5) * 0.37);
    for (const n of [2, 20, 50, 200, 399, 400]) {
      const got = sma(c, n);
      c.forEach((_, i) => {
        if (i < n - 1) expect(got[i]).toBeNull();
        else near(got[i], c.slice(i - n + 1, i + 1).reduce((a, b) => a + b, 0) / n, 9);
      });
    }
  });
  it("the newest average agrees with the last point of the series, and is null with too few closes", () => {
    const c = ramp(60);
    for (const n of [2, 20, 50, 60]) near(lastAverage(c, n), sma(c, n)[59] as number);
    expect(lastAverage(c, 61)).toBeNull();
    expect(lastAverage([], 2)).toBeNull();
    expect(lastAverage(c, 0)).toBeNull();
  });
});

describe("a market's trend", () => {
  const L: Lengths = { s: 20, l: 50 };
  it("is up when close > short average > long average, down when close < short < long, flat otherwise", () => {
    expect(trendOf(ramp(60), L).state).toBe("up");
    expect(trendOf(ramp(60, 200, -1), L).state).toBe("down");
    expect(trendOf([...ramp(59), 120], L).state).toBe("flat");         // a dip: the close is under the short average
    expect(trendOf(Array(60).fill(100), L).state).toBe("flat");         // equal is not above
  });
  it("gives the close against each average in percent, and the short against the long", () => {
    const c = ramp(60);
    const r = trendOf(c, L);
    near(r.a, (c.slice(-20).reduce((x, y) => x + y) / 20));
    near(r.b, (c.slice(-50).reduce((x, y) => x + y) / 50));
    near(r.da, (159 / (r.a as number) - 1) * 100);
    near(r.db, (159 / (r.b as number) - 1) * 100);
    near(r.ab, ((r.a as number) / (r.b as number) - 1) * 100);
    expect([r.close, r.n]).toEqual([159, 60]);
  });
  it("has no state with fewer closes than the long length (the long column is a dash), and no figures at all with fewer than the short length", () => {
    const some = trendOf(ramp(30), L);
    expect(some.state).toBeNull();
    expect(some.da).not.toBeNull();
    expect([some.db, some.ab, some.b]).toEqual([null, null, null]);
    const few = trendOf(ramp(10), L);
    expect([few.state, few.da, few.db]).toEqual([null, null, null]);
    expect(few.close).toBe(109);
    expect(trendOf([], L)).toMatchObject({ state: null, close: null, n: 0 });
    expect(trendOf(undefined, L).state).toBeNull();
  });
  it("changes with the lengths (the same closes, another reading)", () => {
    const c = [...ramp(100), ...ramp(15, 190, -2)];       // up, then a fall
    expect(trendOf(c, { s: 5, l: 10 }).state).toBe("down");
    expect(trendOf(c, { s: 50, l: 100 }).state).toBe("flat");
  });
  it("tallies up, flat and down, leaving out a market with no state", () => {
    expect(tally(["up", "up", "flat", null, "down", null])).toEqual({ up: 2, flat: 1, down: 1 });
    expect(tally([])).toEqual({ up: 0, flat: 0, down: 0 });
  });
});

describe("the longest length offered", () => {
  it("is the fewest closes any market holds, leaving out series under 60 (a market new to the data)", () => {
    expect(lengthMax([252, 251, 249, 250])).toBe(249);
    expect(lengthMax([252, 21, 249, 59, 0])).toBe(249);
    expect(lengthMax([60, 300])).toBe(60);
    expect(lengthMax([59, 20])).toBe(MIN_SERIES);       // nothing long enough: the least offered
    expect(lengthMax([])).toBe(MIN_SERIES);
  });
  it("grows as closes are added", () => {
    expect(lengthMax([250, 300])).toBeLessThan(lengthMax([251, 300]));
  });
});

describe("the two lengths and their limits", () => {
  const max = 249;
  it("short runs from 2 to long - 1, long from short + 1 to the maximum; both whole numbers", () => {
    expect(fits({ s: 20, l: 50 }, max)).toBe(true);
    expect(fits({ s: 2, l: 3 }, max)).toBe(true);
    expect(fits({ s: 248, l: 249 }, max)).toBe(true);
    for (const bad of [{ s: 1, l: 50 }, { s: 50, l: 50 }, { s: 51, l: 50 }, { s: 20, l: 250 }, { s: 2.5, l: 50 }, { s: 20, l: 50.5 }, { s: NaN, l: 50 }, { s: 0, l: 0 }, { s: -5, l: 50 }]) {
      expect(fits(bad, max), JSON.stringify(bad)).toBe(false);
    }
  });
  it("a length set past a limit is held at it", () => {
    expect(setLength({ s: 20, l: 50 }, "s", 49, max)).toEqual({ s: 49, l: 50 });
    expect(setLength({ s: 20, l: 50 }, "s", 50, max)).toEqual({ s: 49, l: 50 });      // short cannot reach long
    expect(setLength({ s: 20, l: 50 }, "s", 999, max)).toEqual({ s: 49, l: 50 });
    expect(setLength({ s: 20, l: 50 }, "s", 1, max)).toEqual({ s: SHORTEST, l: 50 });
    expect(setLength({ s: 20, l: 50 }, "s", -10, max)).toEqual({ s: 2, l: 50 });
    expect(setLength({ s: 20, l: 50 }, "l", 20, max)).toEqual({ s: 20, l: 21 });      // long cannot reach short
    expect(setLength({ s: 20, l: 50 }, "l", 250, max)).toEqual({ s: 20, l: 249 });
    expect(setLength({ s: 20, l: 50 }, "l", 120.4, max)).toEqual({ s: 20, l: 120 });  // whole days
    expect(setLength({ s: 20, l: 50 }, "l", NaN, max)).toEqual({ s: 20, l: 50 });
  });
  it("every pair a user can reach by steps fits the limits", () => {
    let cur: Lengths = { s: 20, l: 50 };
    for (const [k, v] of [["s", 400], ["l", 0], ["s", 3], ["l", 500], ["s", 248], ["l", 1], ["s", 0]] as const) {
      cur = setLength(cur, k, v, max);
      expect(fits(cur, max), JSON.stringify(cur)).toBe(true);
    }
  });
  it("the limits a stepper or the End and Home keys go to", () => {
    expect(limits({ s: 20, l: 50 }, "s", max)).toEqual({ lo: 2, hi: 49 });
    expect(limits({ s: 20, l: 50 }, "l", max)).toEqual({ lo: 21, hi: 249 });
  });
  it("the presets offered are those whose long length fits the data", () => {
    expect(presetsFor(249)).toEqual([[10, 30], [20, 50], [50, 200]]);
    expect(presetsFor(120)).toEqual([[10, 30], [20, 50]]);
    expect(presetsFor(60)).toEqual([[10, 30], [20, 50]]);
    expect(presetsFor(40)).toEqual([[10, 30]]);
  });
});

describe("what is remembered", () => {
  const max = 249;
  it("is saved as '20,50' and read back", () => {
    expect(formatLengths({ s: 25, l: 120 })).toBe("25,120");
    expect(parseLengths("25,120", max)).toEqual({ s: 25, l: 120 });
    expect(initialLengths((k) => (k === STORAGE_KEY ? "10,30" : null), max)).toEqual({ s: 10, l: 30 });
    expect(STORAGE_KEY).toBe("mich.futures.lengths");
  });
  it("is dropped, not bent, when it no longer fits (the data holds fewer closes now) or is not what we wrote", () => {
    expect(parseLengths("50,300", max)).toBeNull();
    expect(parseLengths("50,50", max)).toBeNull();
    expect(parseLengths("1,50", max)).toBeNull();
    for (const junk of ["", "20", "20,", ",50", "a,b", "20,50,70", "20;50", " 20,50", "20,50 ", "-5,50", "2e1,50", "20.5,50", "{}", null, undefined]) expect(parseLengths(junk as string, max), String(junk)).toBeNull();
    expect(initialLengths(() => "50,300", max)).toEqual(DEFAULT_LENGTHS);
  });
  it("falls back to 20 and 50, also when storage is missing or throws (private mode)", () => {
    expect(initialLengths(() => null, max)).toEqual({ s: 20, l: 50 });
    expect(initialLengths(() => { throw new Error("denied"); }, max)).toEqual({ s: 20, l: 50 });
  });
});

describe("the slider's square-root scale", () => {
  const max = 249;
  it("gives short lengths most of the track (20 at 27%, 50 at 44%, 200 at 89%)", () => {
    expect(position(20, max) / SLIDER_MAX).toBeCloseTo(0.27, 2);
    expect(position(50, max) / SLIDER_MAX).toBeCloseTo(0.44, 2);
    expect(position(200, max) / SLIDER_MAX).toBeCloseTo(0.895, 2);
    expect(position(2, max)).toBe(0);
    expect(position(249, max)).toBe(SLIDER_MAX);
  });
  it("round-trips every whole length between 2 and the maximum", () => {
    for (const m of [60, 120, 249, 500]) for (let n = 2; n <= m; n++) expect(valueAt(position(n, m), m), `${n} of ${m}`).toBe(n);
  });
  it("never leaves the limits for any slider position", () => {
    for (let p = -50; p <= SLIDER_MAX + 50; p += 7) {
      const v = valueAt(p, max);
      expect(v).toBeGreaterThanOrEqual(2);
      expect(v).toBeLessThanOrEqual(max);
    }
    expect(valueAt(0, max)).toBe(2);
    expect(valueAt(SLIDER_MAX, max)).toBe(max);
  });
  it("rises with the position", () => {
    let last = 0;
    for (let p = 0; p <= SLIDER_MAX; p++) { const v = valueAt(p, max); expect(v).toBeGreaterThanOrEqual(last); last = v; }
  });
});

describe("chart ticks and labels", () => {
  it("gridlines are round and about three", () => {
    expect(niceStep(3000, 3)).toBe(1000);
    expect(niceStep(7.2, 3)).toBe(2);
    expect(niceStep(0.0009, 3)).toBeCloseTo(0.0005);
    expect(gridlines(4800, 8200, 1000)).toEqual([5000, 6000, 7000, 8000]);
    expect(gridlines(0.1, 0.45, 0.1)).toEqual([0.1, 0.2, 0.3, 0.4]);
  });
  it("a range of float noise (a constant series' average) terminates and gives a few lines at most", () => {
    for (const c of [7.1, 0.1, 1.0845, 2.3, 0.0074, 1e15]) {
      const avg = sma(Array(300).fill(c), 50).filter((v): v is number => v != null);
      const lo = Math.min(...avg), hi = Math.max(...avg);
      expect(gridlines(lo, hi, niceStep(hi - lo, 3)).length, String(c)).toBeLessThanOrEqual(51);
    }
    expect(gridlines(1e15, 1e15 + 0.125, 2e-15).length).toBeLessThanOrEqual(51);
    expect(gridlines(0, 10, 0)).toEqual([]);
    expect(gridlines(NaN, 10, 1)).toEqual([]);
  });
  it("y labels use the decimals the step needs, never more than the market's, and k for big numbers", () => {
    expect(yLabel(3600, 1, 200)).toBe("3,600");   // k is for 10,000 and up
    expect(yLabel(12000, 1, 200)).toBe("12k");
    expect(yLabel(30000, 0, 5000)).toBe("30k");
    expect(yLabel(12500, 0, 100)).toBe("12.5k");
    expect(yLabel(131.5, 3, 0.5)).toBe("131.5");
    expect(yLabel(7000, 2, 1000)).toBe("7,000");
    expect(yLabel(131, 3, 1)).toBe("131");
    expect(yLabel(1.07415, 5, 0.01)).toBe("1.07");
    expect(yLabel(-5, 2, 5)).toBe("\u22125");
  });
  const dates = (n: number, from = "2026-10-01") => Array.from({ length: n }, (_, i) => new Date(Date.parse(from) + i * 864e5).toISOString().slice(0, 10));
  it("a short span is labelled by week, a year by month (January by its year), a long history by year", () => {
    const weekly = xTicks(dates(21, "2026-12-01"), 340);
    expect(weekly.map(([, l]) => l)).toEqual(["7 Dec", "14 Dec", "21 Dec"]);
    const year = xTicks(dates(365, "2025-12-24"), 340);
    expect(year.every(([i]) => i > 0)).toBe(true);
    expect(year.map(([, l]) => l)).toContain("2026");
    const long = xTicks(dates(9000, "2000-09-01"), 330).map(([, l]) => l);
    expect(long.length).toBeLessThanOrEqual(4);
    expect(long.every((l) => /^\d{4}$/.test(l) && Number(l) % 5 === 0)).toBe(true);     // stepped 5 to fit
    expect(xTicks(dates(1), 300)).toEqual([]);
  });
  it("the curve's x labels are years (thinned), or months inside one year", () => {
    expect(curveLabels(["2027-03", "2027-06", "2028-03", "2029-03", "2029-12"], 300).map(([, l]) => l)).toEqual(["2028", "2029"]);
    expect(curveLabels(["2027-03", "2027-04", "2027-05", "2027-06"], 300).map(([, l]) => l)).toEqual(["Mar", "Apr", "May", "Jun"]);
    const many = Array.from({ length: 12 }, (_, i) => `${2027 + i}-03`);
    expect(curveLabels(many, 200).length).toBeLessThanOrEqual(3);
  });
});
