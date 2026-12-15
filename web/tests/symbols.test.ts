import { createElement as h } from "react";
import { renderToStaticMarkup as html } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { OptionsMeta, OptionsResult } from "../lib/options";
import { alignOverlay, benchmarkAsResult, bhSym, canOverlay, sameRange } from "../lib/overlay";
import { allBounds, boundsOf, chipFor, clampDates, offeredSyms, periodLabel, strategySym, symOf } from "../lib/symbols";
import { PeriodSwitch, StrategyList, pageChipLabel } from "../components/OptionsPicker";
import type { Stats } from "../lib/types";

const QQQ = { min: "2012-01-03", max: "2023-12-29" }, SPY = { min: "2010-01-04", max: "2023-12-29" };
const per = (id: string, from: string, to: string) => ({ id, label: "", from, to, sessions: 1 });

describe("the index and its dates", () => {
  it("a chip that reaches before the index's data starts on its first day and says so; its id stays", () => {
    expect(chipFor(per("2010-2023", "2010-01-04", "2023-12-29"), QQQ)).toEqual({ id: "2010-2023", label: "2012\u201323", from: "2012-01-03", to: "2023-12-29" });
    expect(chipFor(per("2010-2015", "2010-01-04", "2015-12-31"), QQQ).label).toBe("2012\u201315");
    expect(chipFor(per("2016-2023", "2016-01-04", "2023-12-29"), QQQ)).toMatchObject({ label: "2016\u201323", from: "2016-01-04" });
    expect(chipFor(per("2020", "2020-01-02", "2020-12-31"), QQQ).label).toBe("2020");
    expect(chipFor(per("2010-2023", "2010-01-04", "2023-12-29"), SPY).label).toBe("2010\u201323"); // SPY is unchanged
  });
  it("labels a period id for the /options switch by the strategy's index", () => {
    expect(periodLabel("2010-2023", QQQ)).toBe("2012\u201323"); expect(periodLabel("2010-2023", null)).toBe("2010\u201323"); expect(periodLabel("2020", QQQ)).toBe("2020");
    expect(periodLabel("2016-2023", QQQ)).toBe("2016\u201323");
  });
  it("custom dates are moved into the index's data; nothing left is the first chip", () => {
    expect(clampDates({ from: "2010-03-01", to: "2015-12-31" }, QQQ, 30)).toEqual({ from: "2012-01-03", to: "2015-12-31" });
    expect(clampDates({ from: "2013-03-01", to: "2015-12-31" }, QQQ, 30)).toEqual({ from: "2013-03-01", to: "2015-12-31" });
    expect(clampDates({ from: "2010-03-01", to: "2011-12-31" }, QQQ, 30)).toBeNull();
    expect(clampDates({ from: "2010-03-01", to: "2012-01-10" }, QQQ, 30)).toBeNull(); // only a week of it left
  });
  it("reads the bounds, and the indexes on offer, from what the API says it can run", () => {
    const meta = { composer: { enabled: true, worker_up: true, date_min: "2010-01-04", date_max: "2023-12-29", symbols: { SPY: { available: true, date_min: "2010-01-04", date_max: "2023-12-29" }, QQQ: { available: true, date_min: "2012-01-03", date_max: "2023-12-29" } } } };
    expect(boundsOf(meta, "QQQ", SPY)).toEqual(QQQ); expect(offeredSyms(meta)).toEqual(["SPY", "QQQ"]);
    const noQ = { composer: { ...meta.composer, symbols: { ...meta.composer.symbols, QQQ: { available: false, date_min: null, date_max: null } } } };
    expect(offeredSyms(noQ)).toEqual(["SPY"]); expect(allBounds(noQ, SPY)).toEqual({ SPY, QQQ: null });
    expect(offeredSyms(null)).toEqual(["SPY"]); expect(allBounds(null, SPY).SPY).toEqual(SPY); // an API that does not say: SPY as it always was
  });
  it("a spec without an index is SPY's; a listed strategy is on its own index, the built-ins on SPY", () => {
    expect(symOf({})).toBe("SPY"); expect(symOf({ underlying: "QQQ" })).toBe("QQQ");
    expect(strategySym({ mine: true, underlying: "QQQ" })).toBe("QQQ"); expect(strategySym({ mine: true })).toBe("SPY"); expect(strategySym({ underlying: "QQQ" })).toBe("SPY");
  });
});

const res = (dates: string[], pf: number[], bench = pf, range = { from: dates[0], to: dates[dates.length - 1] }): OptionsResult => ({
  strategy: { key: "k", label: "k" }, benchmark: { key: "SPY_BUY_HOLD", label: "" }, period: { id: "2010-2023", label: "" }, amount: 10000,
  range: { ...range, sessions: dates.length }, series: { dates, portfolio: pf, benchmark: bench, drawdown: dates.map(() => -0.1), benchmark_drawdown: dates.map(() => -0.2) },
  stats: { portfolio: { cagr: 0.1 } as Stats, benchmark: { cagr: 0.2 } as Stats },
});

describe("an overlay from another index", () => {
  const base = res(["2012-01-03", "2012-01-04", "2012-01-05", "2012-01-06"], [10000, 10100, 10200, 10300]);
  const other = res(["2012-01-03", "2012-01-05", "2012-01-06"], [20000, 22000, 24000]); // SPY lacks the 4th
  it("the same index must have exactly the same sessions", () => { expect(alignOverlay(base, other, "x")).toBeNull(); });
  it("another index is placed on the run's dates by carrying its last value over a missing day, scaled to start together", () => {
    const o = alignOverlay(base, other, "Collar 95/110 \u00b7 SPY", true)!;
    expect(o.portfolio).toEqual([10000, 10000, 11000, 12000]); expect(o.drawdown).toHaveLength(4); expect(o.label).toBe("Collar 95/110 \u00b7 SPY");
    expect(o.stats).toBe(other.stats.portfolio); // its own statistics, over its own sessions
  });
  it("its first and last session may be a few days off the run's (a vendor hole on the run's first or last day), no more than a week", () => {
    const late = alignOverlay(base, res(["2012-01-04", "2012-01-06"], [20000, 24000]), "x", true)!;     // it lacks the run's first day: its first value is carried back
    expect(late.portfolio).toEqual([10000, 10000, 10000, 12000]);
    const early = alignOverlay(base, res(["2012-01-03", "2012-01-05"], [20000, 24000]), "x", true)!;   // it lacks the last day: its last value is carried forward
    expect(early.portfolio).toEqual([10000, 10000, 12000, 12000]);
    const wideBase = res(["2012-01-03", "2012-01-30"], [10000, 11000]);
    expect(alignOverlay(wideBase, res(["2012-01-12", "2012-01-30"], [1, 2]), "x", true)).toBeNull();     // starts 9 days later: not the same run
    expect(alignOverlay(wideBase, res(["2012-01-03", "2012-01-20"], [1, 2]), "x", true)).toBeNull();
    expect(alignOverlay(base, res(["2012-01-04", "2012-01-06"], [1, 2]), "x")).toBeNull();               // the same index must match exactly
  });
  it("a day the other index has and the run lacks is skipped", () => {
    const run = res(["2012-01-03", "2012-01-05", "2012-01-06"], [10000, 10200, 10300]);
    const more = res(["2012-01-03", "2012-01-04", "2012-01-05", "2012-01-06"], [10000, 10100, 10200, 10300]);
    expect(alignOverlay(run, more, "x", true)!.portfolio).toEqual([10000, 10200, 10300]);
  });
  it("an index's buy and hold is its run's benchmark as a result of its own; a stored result stands in only for the same dates", () => {
    const r = res(["2012-01-03", "2012-01-06"], [1, 2], [5, 9]);
    const b = benchmarkAsResult(r);
    expect(b.series.portfolio).toEqual([5, 9]); expect(b.series.drawdown).toEqual([-0.2, -0.2]); expect(b.stats.portfolio).toBe(r.stats.benchmark);
    expect(sameRange(r, r)).toBe(true); expect(sameRange(r, res(["2010-01-04", "2012-01-06"], [1, 2]))).toBe(false);
    expect(bhSym("BH:SPY")).toBe("SPY"); expect(bhSym("BH:IWM")).toBeNull(); expect(bhSym("MINE_X")).toBeNull();
  });
});

describe("/options labels the period chips by the strategy on the page", () => {
  const meta = {
    strategies: [{ key: "SPY_30D_95_110_COLLAR", label: "c", description: "", params: [] }, { key: "MINE_Q", label: "q", mine: true, underlying: "QQQ", description: "", params: [] }],
    periods: [per("2010-2023", "2010-01-04", "2023-12-29"), per("2020", "2020-01-02", "2020-12-31")],
    results: ["SPY_30D_95_110_COLLAR", "MINE_Q"].flatMap((s) => ["2010-2023", "2020"].map((p) => ({ strategy: s, period: p }))), summary: {}, benchmark: { key: "SPY_BUY_HOLD", label: "" },
    composer: { enabled: true, worker_up: true, date_min: "", date_max: "", symbols: { SPY: { available: true, date_min: "2010-01-04", date_max: "2023-12-29" }, QQQ: { available: true, date_min: "2012-01-03", date_max: "2023-12-29" } } },
  } as unknown as OptionsMeta;
  const chips = (s: string) => html(h(PeriodSwitch, { meta, sel: { s, p: "2010-2023" }, onPick: () => {} })).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
  it("a QQQ strategy's first chip reads 2012\u201323, a built-in's 2010\u201323", () => {
    expect(chips("MINE_Q")).toBe("2012\u201323 2020"); expect(chips("SPY_30D_95_110_COLLAR")).toBe("2010\u201323 2020");
  });
  it("the picker sheet's column head (a phone) is the chip's label for the page's index too: QQQ's rows and the re-run SPY rows are 2012\u201323, not 2010\u201323", () => {
    expect(pageChipLabel(meta, { s: "MINE_Q", p: "2010-2023" }, "2010-2023")).toBe("2012\u201323");
    expect(pageChipLabel(meta, { s: "SPY_30D_95_110_COLLAR", p: "2010-2023" }, "2010-2023")).toBe("2010\u201323");
    expect(pageChipLabel(meta, { s: "MINE_Q", p: "2020" }, "2020")).toBe("2020");
  });
  const sums = { "2010-2023": { SPY_30D_95_110_COLLAR: { cagr: 0.09, max_dd: -0.34 }, MINE_Q: { cagr: 0.158, max_dd: -0.325 }, SPY_BUY_HOLD: { cagr: 0.118, max_dd: -0.3 } }, "2020": { SPY_30D_95_110_COLLAR: { cagr: 0.12, max_dd: -0.15 } } };
  const matched = { QQQ: { "2010-2023": { SPY_30D_95_110_COLLAR: { cagr: 0.133, max_dd: -0.281 }, SPY_BUY_HOLD: { cagr: 0.139, max_dd: -0.342 } } } };
  const text = (m: OptionsMeta, s: string, p: string) => html(h(StrategyList, { meta: m, sel: { s, p }, firstColumn: "x", onPick: () => {} })).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
  it("on a QQQ page the SPY rows (built-ins and SPY buy and hold) show their numbers over QQQ's window, not the longer span's", () => {
    const qqq = text({ ...meta, summary: sums, matched } as unknown as OptionsMeta, "MINE_Q", "2010-2023");
    expect(qqq).toContain("+15.8%");                                                                                  // the page's own strategy: its own numbers
    expect(qqq).toContain("+13.3%"); expect(qqq).toContain("\u221228.1%");                                             // the collar over 2012\u201323
    expect(qqq).toContain("+13.9%"); expect(qqq).toContain("\u221234.2%");                                             // so does SPY buy and hold
    expect(qqq).not.toContain("+9.0%"); expect(qqq).not.toContain("+11.8%");                                          // SPY's 2010\u201323 numbers are not shown under 2012\u201323
  });
  it("a dash only while a window run is not done: no entry, or no matched numbers at all (an older API)", () => {
    for (const m of [{ ...meta, summary: sums, matched: { QQQ: { "2010-2023": { SPY_BUY_HOLD: { cagr: 0.139, max_dd: -0.342 } } } } }, { ...meta, summary: sums }]) {
      const qqq = text(m as unknown as OptionsMeta, "MINE_Q", "2010-2023");
      expect(qqq).toContain("+15.8%"); expect(qqq).not.toContain("+13.3%"); expect(qqq).not.toContain("+9.0%"); expect(qqq).toContain("\u2014");
    }
  });
  it("under chips that start inside both windows nothing is re-run: the ordinary numbers", () => {
    const m = { ...meta, summary: sums, matched } as unknown as OptionsMeta;
    expect(text(m, "MINE_Q", "2020")).toContain("+12.0%"); expect(text(m, "MINE_Q", "2020")).not.toContain("+13.3%");
  });
  it("on an SPY page every row keeps its own numbers: the QQQ row too, as the spec has it", () => {
    const spy = text({ ...meta, summary: sums, matched } as unknown as OptionsMeta, "SPY_30D_95_110_COLLAR", "2010-2023");
    expect(spy).toContain("+9.0%"); expect(spy).toContain("+11.8%"); expect(spy).toContain("+15.8%"); expect(spy).not.toContain("+13.3%");
  });
});

describe("which overlays can be laid over a run", () => {
  const meta = {
    strategies: [{ key: "SPY_30D_95_110_COLLAR", label: "c" }, { key: "BULL_PUT_SPREAD", label: "b" }, { key: "MINE_Q", label: "q", mine: true, underlying: "QQQ" }],
    periods: [per("2010-2023", "2010-01-04", "2023-12-29"), per("2016-2023", "2016-01-04", "2023-12-29")],
    results: [{ strategy: "BULL_PUT_SPREAD", period: "2010-2023" }, { strategy: "BULL_PUT_SPREAD", period: "2016-2023" }],
  } as unknown as OptionsMeta;
  const templates = { SPY_30D_95_110_COLLAR: {} };
  it("buy and hold, a saved strategy and a built-in with a template can always be run over the dates", () => {
    const run = { periodId: null, from: "2013-02-01", to: "2014-02-01" };
    expect(canOverlay(meta, "BH:SPY", run, templates)).toBe(true); expect(canOverlay(meta, "MINE_Q", run, templates)).toBe(true); expect(canOverlay(meta, "SPY_30D_95_110_COLLAR", run, templates)).toBe(true);
    expect(canOverlay(meta, "BULL_PUT_SPREAD", run, templates)).toBe(false); expect(canOverlay(meta, "NOPE", run, templates)).toBe(false);
  });
  it("any other built-in only from its stored result, and only when the period is exactly the run's dates (QQQ's 2010-2023 starts in 2012)", () => {
    expect(canOverlay(meta, "BULL_PUT_SPREAD", { periodId: "2016-2023", from: "2016-01-04", to: "2023-12-29" }, templates)).toBe(true);
    expect(canOverlay(meta, "BULL_PUT_SPREAD", { periodId: "2010-2023", from: "2012-01-03", to: "2023-12-29" }, templates)).toBe(false);
    expect(canOverlay(meta, "BULL_PUT_SPREAD", { periodId: "2010-2023", from: "2010-01-04", to: "2023-12-29" }, templates)).toBe(true);
  });
});
