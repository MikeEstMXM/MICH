import { createElement as h } from "react";
import { renderToStaticMarkup as html } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { OptionsMeta, OptionsResult } from "../lib/options";
import { alignOverlay, benchmarkAsResult, bhSym, sameRange } from "../lib/overlay";
import { allBounds, boundsOf, chipFor, clampDates, offeredSyms, periodLabel, strategySym, symOf } from "../lib/symbols";
import { PeriodSwitch } from "../components/OptionsPicker";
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
  it("it still has to start and end where the run does", () => {
    expect(alignOverlay(base, res(["2012-01-04", "2012-01-06"], [1, 2]), "x", true)).toBeNull();
    expect(alignOverlay(base, res(["2012-01-03", "2012-01-05"], [1, 2]), "x", true)).toBeNull();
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
});
