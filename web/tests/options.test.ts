import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getOptionsMeta, getOptionsResult, hasResult, OptionsError, pickStrategy, resolveSelection, shortPeriod } from "../lib/options";
import type { OptionsMeta } from "../lib/options";
import { ChartBlock, StatsGrid } from "../components/ResultParts";
import { PeriodSwitch, StrategyList } from "../components/OptionsPicker";
import type { Stats } from "../lib/types";

const strat = (key: string, label = key) => ({ key, label, description: "", params: [] });
const meta: OptionsMeta = {
  generated_at: "", source_commit: "", amount: 10000, benchmark: { key: "SPY_BUY_HOLD", label: "SPY buy and hold" },
  strategies: [strat("A", "Alpha"), strat("B", "Beta")],
  periods: ["2010-2023", "2010-2015", "2020"].map((id) => ({ id, label: id, from: "", to: "", sessions: 1 })),
  summary: { "2010-2023": { A: { cagr: 0.0896, max_dd: -0.3384 }, B: { cagr: -0.01, max_dd: -0.2 }, SPY_BUY_HOLD: { cagr: 0.118, max_dd: -0.3 } }, "2010-2015": {}, "2020": { B: { cagr: -0.01, max_dd: -0.2 } } },
  results: [{ strategy: "A", period: "2010-2023" }, { strategy: "A", period: "2010-2015" }, { strategy: "A", period: "2020" }, { strategy: "B", period: "2020" }],
};

describe("selection", () => {
  it("shortens period ids for the switch", () => {
    expect(shortPeriod("2010-2023")).toBe("2010\u201323");
    expect(shortPeriod("2016-2023")).toBe("2016\u201323");
    expect(shortPeriod("2022")).toBe("2022");
  });
  it("opens the link's pick, else the saved one, else the first strategy over the full span", () => {
    expect(resolveSelection(meta, { s: "A", p: "2020" }, { s: "B", p: "2020" })).toEqual({ s: "A", p: "2020" });
    expect(resolveSelection(meta, {}, { s: "B", p: "2020" })).toEqual({ s: "B", p: "2020" });
    expect(resolveSelection(meta, {}, null)).toEqual({ s: "A", p: "2010-2023" });
  });
  it("ignores names that are not in the manifest, and pairs with no result", () => {
    expect(resolveSelection(meta, { s: "../x", p: "9999" }, { s: 5, p: {} })).toEqual({ s: "A", p: "2010-2023" });
    expect(resolveSelection(meta, { s: "B", p: "2010-2023" }, null)).toEqual({ s: "B", p: "2020" }); // B only has 2020
  });
  it("keeps the period when picking a strategy, or moves to one it has", () => {
    expect(pickStrategy(meta, { s: "A", p: "2020" }, "B")).toEqual({ s: "B", p: "2020" });
    expect(pickStrategy(meta, { s: "A", p: "2010-2023" }, "B")).toEqual({ s: "B", p: "2020" });
    expect(hasResult(meta, "B", "2010-2015")).toBe(false);
  });
});

describe("api client", () => {
  afterEach(() => vi.unstubAllGlobals());
  const answer = (init: { status?: number; type?: ResponseType; body?: unknown }) =>
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: (init.status ?? 200) < 400, status: init.status ?? 200, type: init.type ?? "basic", json: async () => init.body })));
  it("asks for the right URLs and never follows a redirect", async () => {
    answer({ body: meta });
    await getOptionsMeta();
    await getOptionsResult({ s: "A", p: "2010-2023" });
    const calls = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls;
    expect(calls[0][0]).toBe("/api/options/meta");
    expect(calls[1][0]).toBe("/api/options/result?strategy=A&period=2010-2023");
    expect(calls[0][1].redirect).toBe("manual");
  });
  it("reads 401 and Access's login redirect as signed out", async () => {
    answer({ status: 401 });
    await expect(getOptionsMeta()).rejects.toMatchObject({ kind: "signin" });
    answer({ status: 0, type: "opaqueredirect" });
    await expect(getOptionsMeta()).rejects.toMatchObject({ kind: "signin" });
  });
  it("keeps a request cancelled while its body is arriving an abort, not a failure", async () => {
    const ctl = new AbortController();
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, type: "basic", json: async () => { ctl.abort(); throw new DOMException("aborted", "AbortError"); } })));
    const err = await getOptionsResult({ s: "A", p: "2020" }, ctl.signal).catch((e) => e);
    expect(err).not.toBeInstanceOf(OptionsError);
    expect((err as Error).name).toBe("AbortError");
  });
  it("reads anything else as offline", async () => {
    answer({ status: 503 });
    await expect(getOptionsMeta()).rejects.toBeInstanceOf(OptionsError);
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network"); }));
    await expect(getOptionsMeta()).rejects.toMatchObject({ kind: "offline" });
  });
});

const dd = { depth: -0.2, peak_date: "2020-02-19", trough_date: "2020-03-23", recovery_date: null, sessions_to_trough: 5, sessions_to_recovery: null };
const stats = (years: number, cagr: number | null): Stats => ({ end_value: 11000, total_return: 0.1, cagr, years, volatility: 0.1, sharpe: 1, max_drawdown: dd });

describe("shared result parts", () => {
  it("shows CAGR for a calendar year on the options page and blanks it on the simulator", () => {
    const html = (minYears?: number) => renderToStaticMarkup(createElement(StatsGrid, { p: stats(0.9966, 0.108), b: stats(0.9966, 0.17), bench: "SPY", minYears }));
    expect(html(0.95)).toContain("+10.8%");
    expect(html()).toContain("Under a year");
    expect(html()).not.toContain("+10.8%");
  });
  const series = { dates: ["2020-01-02", "2020-01-03"], portfolio: [10000, 9000], benchmark: [10000, 9500], drawdown: [0, -0.1], benchmark_drawdown: [0, -0.05] };
  const block = (benchDrawdown?: boolean, hint = false) => renderToStaticMarkup(createElement(ChartBlock, {
    amount: 10000, series, p: stats(1, 0.1), bench: "SPY", seriesLabel: "Strategy", events: [], hint, benchDrawdown, log: false, setLog: () => {}, chartLabel: "x",
  }));
  it("adds the benchmark's drawdown to the readout only when asked", () => {
    expect(block(true)).toContain('<span class="vs">SPY \u22125.0%</span>');
    expect(block(false)).not.toContain('class="vs"');
    expect(block()).not.toContain('class="vs"');
  });
  it("shows the drag hint only when asked", () => {
    expect(block(false, true)).toContain("Drag across either chart");
    expect(block(true, false)).not.toContain("Drag across");
  });
});

describe("picker", () => {
  const sel = { s: "A", p: "2010-2023" };
  const list = renderToStaticMarkup(createElement(StrategyList, { meta, sel, firstColumn: "2010\u201323", onPick: () => {} }));
  it("lists every strategy in manifest order with CAGR and max drawdown, SPY last and not clickable", () => {
    expect(list.indexOf("Alpha")).toBeLessThan(list.indexOf("Beta"));
    expect(list.indexOf("Beta")).toBeLessThan(list.indexOf("SPY buy and hold"));
    expect(list).toContain("+9.0%");
    expect(list).toContain("\u221233.8%");
    expect(list).toMatch(/<div class="strat-row bench">/);
    expect(list.match(/<button/g)?.length).toBe(2);
  });
  it("keeps the sign of a negative CAGR", () => {
    const html = renderToStaticMarkup(createElement(StrategyList, { meta, sel: { s: "B", p: "2020" }, firstColumn: "2020", onPick: () => {} }));
    expect(html).toContain("\u22121.0%</span><span class=\"n dd\">\u221220.0%");
  });
  it("marks the chosen row, and shows a dash where a strategy has no result for the period", () => {
    expect(list.match(/aria-current="true"/g)?.length).toBe(1);
    expect(list).toMatch(/aria-current="true"[^>]*><span class="who"><span class="nm">Alpha/);
    const other = renderToStaticMarkup(createElement(StrategyList, { meta, sel: { s: "A", p: "2010-2015" }, firstColumn: "x", onPick: () => {} }));
    expect(other).toContain("\u2014");
  });
  it("disables a period the strategy has no result for", () => {
    const html = renderToStaticMarkup(createElement(PeriodSwitch, { meta, sel: { s: "B", p: "2020" }, onPick: () => {} }));
    expect(html.match(/disabled/g)?.length).toBe(2);
    expect(html).toContain('aria-checked="true"');
  });
});
