import { createElement as h } from "react";
import { renderToStaticMarkup as html } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Leg, Template, Spec, Fact } from "../lib/compose";
import type { OptionsMeta } from "../lib/options";
import type { Stats } from "../lib/types";
import { StrategyList } from "../components/OptionsPicker";
import { OptionsResults } from "../components/OptionsResults";
import { Headline, StatsGrid } from "../components/ResultParts";
import { ComposeActions, type RunView } from "../components/compose/ComposeActions";
import { ComposeHead } from "../components/compose/ComposeHead";
import { ConditionsBlock, HoldingBlock, LegsBlock } from "../components/compose/Blocks";
import { PayoffChart } from "../components/compose/PayoffChart";
import { PeriodBlock } from "../components/compose/PeriodBlock";
import { StartFrom } from "../components/compose/StartFrom";
import { Stepper } from "../components/compose/Stepper";
import { MOVES } from "../lib/compose-draft";
import { overlayGroups } from "../lib/overlay";
import type { OptionsResult } from "../lib/options";
import { IndexBlock } from "../components/compose/IndexBlock";
import { ComposeResult } from "../components/compose/ComposeResult";
import { chipFor } from "../lib/symbols";

const noop = () => {};
const buy = (type: "put" | "call", pct: number, over: Partial<Leg> = {}): Leg => ({ side: "buy", type, strike: { pct_of_spot: pct }, qty: { per_100_shares: 1 }, ...over });
const sell = (type: "put" | "call", pct: number, over: Partial<Leg> = {}): Leg => ({ side: "sell", type, strike: { pct_of_spot: pct }, qty: { per_100_shares: 1 }, ...over });
const spec = (legs: Leg[], over: Partial<Spec> = {}): Spec => ({ version: 2, core: { pct: 100 }, dte: 30, legs, when: {}, ...over });
const txt = (markup: string) => markup.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

describe("Start from", () => {
  const t = (id: string, label: string): Template => ({ id, label, description: "", builtin: null, verified: true, spec: spec([]) });
  const preview = { code_line: "+P95 \u2212C110 \u00b7 30d", curve: MOVES.map((m) => ({ move: m, pnl: Math.max(-0.05, Math.min(0.1, m)) })) } as never;
  it("lists the templates with their code line and shape, the previewed one marked", () => {
    const m = html(h(StartFrom, { templates: [t("collar", "Collar 95/110"), t("blank", "Blank")], previews: { collar: preview }, sym: "SPY", hover: "collar", onHover: noop, onPick: noop, canKeep: false, onKeep: noop }));
    expect(m).toContain("Start from");
    expect(m).toContain("Collar 95/110");
    expect(m).toContain("+P95 \u2212C110");
    expect(m).toContain('<span class="sep-dot">'); // the separator is the design system's dot
    expect(m).toContain(">SPY<"); // Blank's code line, before its preview arrives: the index
    expect(m.match(/<svg class="thumb"/g)).toHaveLength(2);
    expect(m).toContain('data-preview="true"');
    expect(m).not.toContain("Keep editing");
  });
  it("offers Keep editing only when there is a draft to go back to", () => {
    expect(html(h(StartFrom, { templates: [], previews: {}, sym: "SPY", hover: null, onHover: noop, onPick: noop, canKeep: true, onKeep: noop }))).toContain("Keep editing");
  });
});

describe("the head", () => {
  it("shows the name, 'draft' and the code line, the sentence and the minimum", () => {
    const m = html(h(ComposeHead, { title: "Collar 95/110", code: "+P95 \u2212C110 \u00b7 30d", draft: true, sentence: "Hold SPY. Every 30 days, buy a put 5% below.", amount: 74200, spot: 705.29, sym: "SPY", start: false }));
    expect(txt(m)).toContain("Collar 95/110 draft \u00b7 +P95 \u2212C110 \u00b7 30d");
    expect(m).toContain("Hold SPY. Every 30 days, buy a put 5% below.");
    expect(txt(m)).toContain("Min $74,200 \u00b7 at SPY $705.29");
  });
  it("a saved strategy has just its code line, and Start has no code line and keeps the sentence off the phone", () => {
    expect(html(h(ComposeHead, { title: "Wide", code: "+P90", draft: false, sentence: "s", amount: 1, spot: 1, sym: "SPY", start: false }))).not.toContain("draft");
    const m = html(h(ComposeHead, { title: "New strategy", code: "x", draft: false, sentence: "s", amount: 1, spot: 1, sym: "SPY", start: true }));
    expect(m).not.toContain('class="code"');
    expect(m).toContain("cmp-sentence desk-only");
  });
  it("reads a missing minimum as a dash", () => {
    expect(txt(html(h(ComposeHead, { title: "t", code: "c", draft: true, sentence: "s", amount: null, spot: 700, sym: "SPY", start: false })))).toContain("Min \u2014 \u00b7 at SPY $700.00");
  });
});

describe("the blocks", () => {
  const facts: Fact[] = [{ leg: 1, text: "Needs 100 shares per short call", blocking: true }, { leg: 0, text: "Cancels leg 1", blocking: false }];
  it("Holding: one row; a fill track; says what is in cash", () => {
    const m = html(h(HoldingBlock, { spec: spec([], { core: { pct: 80 } }), open: null, setOpen: noop, edit: noop }));
    expect(m).toContain("Holding"); expect(txt(m)).toContain("SPY 20% cash at the T-bill rate 80%");
    expect(m).toContain('aria-expanded="false"'); expect(m).toContain('style="width:80%"');
    expect(txt(html(h(HoldingBlock, { spec: spec([], { core: { pct: 0 } }), open: null, setOpen: noop, edit: noop })))).toContain("all cash at the T-bill rate");
    expect(txt(html(h(HoldingBlock, { spec: spec([]), open: null, setOpen: noop, edit: noop })))).not.toContain("cash at the T-bill");
  });
  it("Holding open: the editor under the row, one open row", () => {
    const m = html(h(HoldingBlock, { spec: spec([]), open: "core", setOpen: noop, edit: noop }));
    expect(m).toContain('aria-expanded="true"'); expect(m).toContain('id="ed-core"'); expect(m).toContain('role="slider"'); expect(m).toContain("Done");
  });
  it("Legs: title, size and exit under the name, the price line, the value; facts on the leg they name, red when they stop Run", () => {
    const s = spec([buy("put", 95, { exit: { type: "close_at_dte", dte: 7 } }), sell("call", 110, { qty: { per_100_shares: 0.4 } })]);
    const m = html(h(LegsBlock, { spec: s, facts, legs: [], spot: 705, open: null, setOpen: noop, edit: noop }));
    expect(txt(m)).toContain("2 of 4");
    expect(txt(m)).toContain("Buy put 1 per 100 shares \u00b7 close at 7 days left");
    expect(txt(m)).toContain("Sell call 0.4 per 100 shares");
    expect(m).toContain('<span class="fact-line off">Needs 100 shares per short call</span>'); // blocks Run
    expect(m).toContain('<span class="fact-line">Cancels leg 1</span>'); // just a fact
    expect(m).toContain("Add a leg");
    expect(m.match(/class="dot sell"/g)).toHaveLength(1); // a sold leg is a ring
    expect(txt(m)).toContain("Days to expiry 21 30 45 60");
  });
  it("Legs: a fourth leg closes Add a leg; no legs means no Days to expiry", () => {
    const four = spec([buy("put", 95), buy("put", 90), buy("put", 85), buy("put", 80)]);
    expect(html(h(LegsBlock, { spec: four, facts: [], legs: [], spot: 705, open: null, setOpen: noop, edit: noop }))).not.toContain("Add a leg");
    expect(html(h(LegsBlock, { spec: spec([]), facts: [], legs: [], spot: 705, open: null, setOpen: noop, edit: noop }))).not.toContain("Days to expiry");
  });
  it("Leg editor: Buy|Sell, Put|Call, % or \u0394, size, exit; Budget only on a bought leg", () => {
    const open = (l: Leg) => html(h(LegsBlock, { spec: spec([l]), facts: [], legs: [], spot: 705, open: "leg:0", setOpen: noop, edit: noop }));
    const b = open(buy("put", 95));
    for (const w of ["Buy", "Sell", "Put", "Call", "Strike", "Per 100", "Budget", "Expiry", "Days left", "Profit", "Loss", "Remove", "Done", "$705"]) expect(b).toContain(w);
    expect(b).toContain('aria-valuenow="95"'); expect(b).toContain("95% \u00b7 $670");
    expect(open(sell("call", 110))).not.toContain("Budget");
    const d = open({ side: "sell", type: "call", strike: { delta: 0.25 }, qty: { per_100_shares: 1 } });
    expect(d).toContain("\u03940.25 \u00b7 100% today"); expect(d).toContain('aria-readonly="true"'); expect(d).toContain("delta");
  });
  it("Only when: Always with a plus; the condition in words; Add a condition under one", () => {
    const none = html(h(ConditionsBlock, { spec: spec([]), facts: [], open: null, setOpen: noop, edit: noop }));
    expect(txt(none)).toContain("Always");
    const one = html(h(ConditionsBlock, { spec: spec([buy("put", 95)], { when: { vs_sma: { side: "above", days: 200 } } }), facts: [], open: null, setOpen: noop, edit: noop }));
    expect(txt(one)).toContain("SPY above its 200-day average"); expect(txt(one)).toContain("Add a condition"); expect(one).not.toContain("Always");
    const two = html(h(ConditionsBlock, { spec: spec([buy("put", 95)], { when: { vs_sma: { side: "above", days: 50 }, iv: { side: "below", pct: 25 } } }), facts: [], open: null, setOpen: noop, edit: noop }));
    expect(txt(two)).toContain("Implied volatility below 25%"); expect(two).not.toContain("Add a condition");
  });
  it("Only when: a condition with no legs says so", () => {
    const m = html(h(ConditionsBlock, { spec: spec([], { when: { iv: { side: "below", pct: 25 } } }), facts: [{ leg: null, text: "No legs to switch", blocking: false }], open: null, setOpen: noop, edit: noop }));
    expect(m).toContain('<span class="fact-line">No legs to switch</span>');
  });
  it("Only when: the other kind cannot be picked when it is already there", () => {
    const m = html(h(ConditionsBlock, { spec: spec([buy("put", 95)], { when: { vs_sma: { side: "above", days: 50 }, iv: { side: "below", pct: 25 } } }), facts: [], open: "cond:sma", setOpen: noop, edit: noop }));
    expect(m).toMatch(/<button[^>]*role="radio"[^>]*disabled=""[^>]*>Volatility/);
  });
});

describe("the stepper", () => {
  it("reads 1, 0.4 and 1.5 plainly, and a delta with two places", () => {
    expect(html(h(Stepper, { value: 1, unit: "per 100 shares", min: 0.1, max: 2, step: 0.1, label: "Size", onChange: noop }))).toContain('value="1"');
    expect(html(h(Stepper, { value: 0.4, unit: "per 100 shares", min: 0.1, max: 2, step: 0.1, label: "Size", onChange: noop }))).toContain('value="0.4"');
    expect(html(h(Stepper, { value: 0.25, unit: "delta", min: 0.05, max: 0.5, step: 0.01, label: "Delta", onChange: noop }))).toContain('value="0.25"');
    expect(html(h(Stepper, { value: 0.3, unit: "delta", min: 0.05, max: 0.5, step: 0.01, label: "Delta", onChange: noop }))).toContain('value="0.30"');
  });
  it("disables Less at the floor and More at the ceiling, and the value is typeable", () => {
    const lo = html(h(Stepper, { value: 0.1, unit: "x", min: 0.1, max: 2, step: 0.1, label: "S", onChange: noop }));
    expect(lo).toMatch(/aria-label="Less" disabled=""/); expect(lo).not.toMatch(/aria-label="More" disabled=""/);
    expect(html(h(Stepper, { value: 2, unit: "x", min: 0.1, max: 2, step: 0.1, label: "S", onChange: noop }))).toMatch(/aria-label="More" disabled=""/);
    expect(lo).toContain('inputMode="decimal"');
  });
});

describe("period", () => {
  const periods = [{ id: "2010-2023", label: "", from: "2010-01-04", to: "2023-12-29", sessions: 1 }, { id: "2020", label: "", from: "2020-01-02", to: "2020-12-31", sessions: 1 }];
  const chips = periods.map((p) => chipFor(p, { min: "2010-01-04", max: "2023-12-29" }));
  it("shows the chips, and Other dates until custom dates replace the choice", () => {
    const a = html(h(PeriodBlock, { chips, period: "2010-2023", custom: null, min: "2010-01-04", max: "2023-12-29", valid: true, onPeriod: noop, onOpenCustom: noop, onDates: noop }));
    expect(a).toContain("2010\u201323"); expect(a).toContain("Other dates"); expect(a).toContain('aria-checked="true"');
    const b = html(h(PeriodBlock, { chips, period: "2010-2023", custom: { from: "2015-01-02", to: "2019-12-31" }, min: "2010-01-04", max: "2023-12-29", valid: true, onPeriod: noop, onOpenCustom: noop, onDates: noop }));
    expect(b).not.toContain("Other dates"); expect(b).toContain('type="date"'); expect(b).not.toContain('aria-checked="true"'); expect(b).toContain('min="2010-01-04"'); expect(b).toContain('max="2023-12-29"');
    expect(b).not.toContain("invalid");
  });
  it("marks both dates when they are not a range", () => {
    const m = html(h(PeriodBlock, { chips, period: "2020", custom: { from: "2019-12-31", to: "2015-01-02" }, min: "2010-01-04", max: "2023-12-29", valid: false, onPeriod: noop, onOpenCustom: noop, onDates: noop }));
    expect(m.match(/class="input invalid"/g)).toHaveLength(2);
  });
});

describe("Run and Save", () => {
  const base = { runLabel: "Run 2010\u201323", run: { status: "idle" } as RunView, why: null as string[] | null, canRun: true, dirty: true, forked: false, savePanel: false, name: "Collar 92/110", setName: noop, saving: false, saveError: "", onRun: noop, onOpenSave: noop, onSave: noop, onCancelSave: noop };
  const view = (over: Partial<typeof base>) => html(h(ComposeActions, { ...base, ...over }));
  it("ready: Run with the period, Save", () => {
    const m = view({});
    expect(txt(m)).toContain("Run 2010\u201323 Save"); expect(m).not.toContain("disabled"); expect(m).not.toContain("start-why");
  });
  it("a saved strategy switched to another index offers Save as new", () => {
    expect(txt(view({ forked: true }))).toContain("Save as new");
    expect(txt(view({ forked: false }))).not.toContain("Save as new");
  });
  it("a fact that blocks Run holds the button and says which leg", () => {
    const m = view({ canRun: false, why: ["Needs 100 shares per short call", "leg 2"] });
    expect(m).toMatch(/btn btn-primary"[^>]*disabled=""/); expect(txt(m)).toContain("Needs 100 shares per short call \u00b7 leg 2");
  });
  it("queued: keeps its fill, spinner, Waiting \u00b7 N ahead", () => {
    const m = view({ run: { status: "queued", ahead: 1 } });
    expect(m).toContain("btn btn-primary busy"); expect(m).toContain("spinner"); expect(txt(m)).toContain("Waiting \u00b7 1 ahead"); expect(m).toContain('aria-busy="true"');
    expect(txt(view({ run: { status: "queued", ahead: null } }))).toContain("Waiting");
  });
  it("running: spinner and the elapsed time; Save stays usable", () => {
    const m = view({ run: { status: "running", elapsed: 74 } });
    expect(txt(m)).toContain("Running 1:14"); expect(m).toMatch(/btn btn-secondary"[^>]*>Save/); expect(m).not.toMatch(/btn btn-secondary"[^>]*disabled/);
    expect(txt(view({ run: { status: "running", elapsed: 5 } }))).toContain("Running 0:05");
  });
  it("failed: Run is back, and the reason sits under the buttons", () => {
    const m = view({ run: { status: "failed", error: "timed out after 4 minutes" } });
    expect(m).not.toMatch(/btn btn-primary"[^>]*disabled/); expect(txt(m)).toContain("Run failed \u00b7 timed out after 4 minutes");
  });
  it("saved with no changes since: the second button reads Saved and is disabled", () => {
    expect(view({ dirty: false })).toMatch(/btn btn-secondary"[^>]*disabled=""[^>]*>Saved/);
  });
  it("the Save panel replaces the row: Name prefilled, Save, Cancel", () => {
    const m = view({ savePanel: true });
    expect(m).toContain("start-panel"); expect(txt(m)).toContain("Name"); expect(m).toContain('value="Collar 92/110"'); expect(m).toContain('maxLength="40"'); expect(txt(m)).toContain("Save Cancel");
    expect(m).not.toContain("Run 2010");
  });
  it("saving: the input is disabled, Save shows the spinner and there is no Cancel; an API refusal reads under it", () => {
    const m = view({ savePanel: true, saving: true });
    expect(m).toContain("input disabled"); expect(txt(m)).toContain("Saving\u2026"); expect(m).not.toContain("Cancel");
    expect(txt(view({ savePanel: true, saveError: "You already have a strategy called Soft collar." }))).toContain("You already have a strategy called Soft collar.");
  });
  it("a blank name cannot be saved", () => {
    expect(view({ savePanel: true, name: "  " })).toMatch(/btn btn-primary"[^>]*disabled=""/);
  });
});

describe("the shape", () => {
  const render = (curve: number[] | null) => html(h(PayoffChart, { curve, dte: 30, spot: 705.29, sym: "SPY", kinks: [], openLeg: null, label: "shape" }));
  it("reads At expiry \u00b7 days and the strategy's worst and best", () => {
    const m = render(MOVES.map((v) => Math.max(-0.054, Math.min(0.096, v))));
    expect(txt(m)).toContain("At expiry \u00b7 30 days"); expect(txt(m)).toContain("Strategy \u22125.4% to +9.6% SPY");
  });
  it("has no range before there is a curve", () => {
    expect(txt(render(null))).toContain("Strategy \u2014");
  });
});

describe("Mine in the picker", () => {
  const strat = (key: string, label: string, over = {}) => ({ key, label, description: "", params: [], ...over });
  const meta: OptionsMeta = {
    generated_at: "", source_commit: "", amount: 10000, benchmark: { key: "SPY_BUY_HOLD", label: "SPY buy and hold" },
    strategies: [strat("A", "Alpha"), strat("MINE_00000001", "Old one", { mine: true, code_line: "+P95 \u2212C110 \u00b7 30d", created: "2026-12-01T00:00:00Z" }),
      strat("MINE_00000002", "New one", { mine: true, code_line: "+P90 \u00b7 45d", created: "2026-12-10T00:00:00Z" })],
    periods: [{ id: "2010-2023", label: "", from: "", to: "", sessions: 1 }],
    summary: { "2010-2023": { A: { cagr: 0.0896, max_dd: -0.3384 }, MINE_00000002: { cagr: 0.05, max_dd: -0.2 }, SPY_BUY_HOLD: { cagr: 0.118, max_dd: -0.3 } } },
    results: [{ strategy: "A", period: "2010-2023" }, { strategy: "MINE_00000002", period: "2010-2023" }],
  };
  it("puts saved strategies first, newest first, with their code line and dashes while a period is still running", () => {
    const m = html(h(StrategyList, { meta, sel: { s: "A", p: "2010-2023" }, firstColumn: "Strategy", onPick: noop }));
    expect(m.indexOf("Mine")).toBeLessThan(m.indexOf("Strategy"));
    expect(m.indexOf("New one")).toBeLessThan(m.indexOf("Old one"));
    expect(m.indexOf("Old one")).toBeLessThan(m.indexOf("Alpha"));
    expect(txt(m)).toContain("New one +P90 \u00b7 45d +5.0% \u221220.0%");
    expect(txt(m)).toContain("Old one +P95 \u2212C110 \u00b7 30d \u2014 \u2014");
    expect(m).toContain('<span class="sep-dot">');
    expect(txt(m)).toContain("SPY buy and hold SPY_BUY_HOLD");
  });
  it("is the old list, unchanged, when nothing is saved", () => {
    const none = { ...meta, strategies: [strat("A", "Alpha")] };
    const m = html(h(StrategyList, { meta: none, sel: { s: "A", p: "2010-2023" }, firstColumn: "Strategy", onPick: noop }));
    expect(m).not.toContain("Mine");
    expect(m.match(/strat-cols/g)).toHaveLength(1);
    expect(m).toContain('<ul class="strat-list">');
  });
});

describe("the shared result parts stay as they were without an overlay", () => {
  const dd = { depth: -0.2, peak_date: "2020-02-19", trough_date: "2020-03-23", recovery_date: "2020-08-18", sessions_to_trough: 23, sessions_to_recovery: 100 };
  const stats = (r: number): Stats => ({ end_value: 10000 * (1 + r), total_return: r, cagr: r / 8, years: 8, volatility: 0.15, sharpe: 0.8, max_drawdown: dd });
  const o = { label: "Collar 95/110", portfolio: [10000, 12660], drawdown: [0, -0.1], stats: stats(1.266) };
  it("Headline and the stats grid grow a third line only when given one", () => {
    const base = html(h(Headline, { amount: 10000, from: "2016-01-04", to: "2023-12-29", p: stats(1.19), b: stats(1.58), bench: "SPY" }));
    expect(base).toContain('<span class="vs">SPY +158.0%</span></p>');
    const withO = html(h(Headline, { amount: 10000, from: "2016-01-04", to: "2023-12-29", p: stats(1.19), b: stats(1.58), bench: "SPY", overlay: o }));
    expect(withO).toContain('<span class="vs">Collar 95/110 +126.6%</span>');
    const g = html(h(StatsGrid, { p: stats(1.19), b: stats(1.58), bench: "SPY" }));
    expect(g).not.toContain("c o");
    const go = html(h(StatsGrid, { p: stats(1.19), b: stats(1.58), bench: "SPY", overlay: o }));
    expect(go.match(/class="c o"/g)).toHaveLength(5); // total return, CAGR, volatility, Sharpe, max drawdown
    expect(txt(go)).toContain("Collar 95/110 +126.6%");
    expect(txt(go)).toContain("Collar 95/110 \u221220.0%");
  });
});

describe("a saved strategy on /options", () => {
  const dd = { depth: -0.2, peak_date: "2020-02-19", trough_date: "2020-03-23", recovery_date: null, sessions_to_trough: 23, sessions_to_recovery: null };
  const st: Stats = { end_value: 12000, total_return: 0.2, cagr: 0.02, years: 8, volatility: 0.15, sharpe: 0.8, max_drawdown: dd };
  const result = { strategy: { key: "MINE_00000001", label: "Wide collar" }, benchmark: { key: "SPY_BUY_HOLD", label: "SPY" }, period: { id: "2010-2023", label: "" }, amount: 10000,
    range: { from: "2016-01-04", to: "2023-12-29", sessions: 2 }, series: { dates: ["2016-01-04", "2023-12-29"], portfolio: [10000, 12000], benchmark: [10000, 12500], drawdown: [0, 0], benchmark_drawdown: [0, 0] },
    stats: { portfolio: st, benchmark: st } };
  const strategy = { key: "MINE_00000001", label: "Wide collar", description: "Hold SPY.", params: [{ key: "core", label: "SPY held", value: "100%" }], mine: true };
  it("shows Edit, its sentence and its facts, and no Start block", () => {
    const m = html(h(OptionsResults, { result, strategy, log: false, setLog: noop, mine: { id: "MINE_00000001", sentence: "Hold SPY. Every 30 days, buy a put 10% below.", facts: [["Holding", "100% SPY"], ["Buy put", "90% \u00b7 1 per 100"]] }, start: undefined }));
    expect(m).toContain('<a class="text-btn" href="/options/compose?id=MINE_00000001">Edit</a>');
    expect(m).toContain("Hold SPY. Every 30 days, buy a put 10% below.");
    expect(txt(m)).toContain("Holding 100% SPY Buy put 90% \u00b7 1 per 100");
    expect(m).not.toContain("SPY held");
    expect(m).not.toContain("Start paper trading");
  });
  it("a built-in keeps its parameter list", () => {
    const m = html(h(OptionsResults, { result, strategy: { ...strategy, mine: false }, log: false, setLog: noop }));
    expect(m).toContain("SPY held"); expect(m).not.toContain(">Edit<");
  });
});

describe("the index on the page", () => {
  it("the picker is the Index segment: a radio per index, the chosen one checked; one index alone is no choice", () => {
    const m = html(h(IndexBlock, { syms: ["SPY", "QQQ"], value: "QQQ", onPick: noop }));
    expect(m).toContain('aria-label="Index"'); expect(m).toContain("cmp-index");
    expect(m.match(/role="radio"/g)).toHaveLength(2); expect(m).toMatch(/aria-checked="true"[^>]*>QQQ</);
    expect(html(h(IndexBlock, { syms: ["SPY"], value: "SPY", onPick: noop }))).toBe("");
  });
  it("Holding, its editor, the condition and the minimum name the strategy's index", () => {
    const q = spec([], { underlying: "QQQ", core: { pct: 80 }, when: { vs_sma: { side: "above", days: 50 } } });
    const holding = html(h(HoldingBlock, { spec: q, open: "core", setOpen: noop, edit: noop }));
    expect(txt(holding)).toContain("QQQ"); expect(holding).not.toContain("SPY"); expect(holding).toContain("QQQ share of capital"); expect(txt(holding)).toContain("80% QQQ");
    const cond = html(h(ConditionsBlock, { spec: q, facts: [], open: null, setOpen: noop, edit: noop }));
    expect(txt(cond)).toContain("QQQ above its 50-day average"); expect(cond).not.toContain("SPY");
    const open = html(h(ConditionsBlock, { spec: q, facts: [], open: "cond:sma", setOpen: noop, edit: noop }));
    expect(txt(open)).toContain("QQQ trend"); expect(open).not.toContain("SPY");
    expect(txt(html(h(ComposeHead, { title: "t", code: "QQQ \u00b7 +P95", draft: true, sentence: "Hold QQQ.", amount: 64200, spot: 641.2, sym: "QQQ", start: false })))).toContain("Min $64,200 \u00b7 at QQQ $641.20");
  });
  it("the shape names the index in its readout, its legend and its axis", () => {
    const m = html(h(PayoffChart, { curve: MOVES.map((x) => x / 2), dte: 30, spot: 641.2, sym: "QQQ", kinks: [], openLeg: null, label: "Profit or loss at expiry against QQQ's move" }));
    expect(m).not.toContain("SPY"); expect(m).toContain("QQQ");
  });
  it("Start's Blank row says the index until its preview is in, then the API's code line", () => {
    const t: Template = { id: "blank", label: "Blank", description: "", builtin: null, verified: false, spec: spec([]) };
    expect(txt(html(h(StartFrom, { templates: [t], previews: {}, sym: "QQQ", hover: null, onHover: noop, onPick: noop, canKeep: false, onKeep: noop })))).toContain("Blank QQQ");
    expect(txt(html(h(StartFrom, { templates: [t], previews: { blank: { code_line: "QQQ", curve: [] } as never }, sym: "QQQ", hover: null, onHover: noop, onPick: noop, canKeep: false, onKeep: noop })))).toContain("Blank QQQ");
  });
  it("the period chips of an index whose data starts later keep their ids and say where they really start", () => {
    const periods = [{ id: "2010-2023", label: "", from: "2010-01-04", to: "2023-12-29", sessions: 1 }, { id: "2010-2015", label: "", from: "2010-01-04", to: "2015-12-31", sessions: 1 }, { id: "2016-2023", label: "", from: "2016-01-04", to: "2023-12-29", sessions: 1 }, { id: "2020", label: "", from: "2020-01-02", to: "2020-12-31", sessions: 1 }];
    const chips = periods.map((p) => chipFor(p, { min: "2012-01-03", max: "2023-12-29" }));
    const m = html(h(PeriodBlock, { chips, period: "2010-2023", custom: null, min: "2012-01-03", max: "2023-12-29", valid: true, onPeriod: noop, onOpenCustom: noop, onDates: noop }));
    expect(txt(m)).toContain("2012\u201323 2012\u201315 2016\u201323 2020"); expect(m).not.toContain("2010");
  });
});

describe("the overlay choices on the page", () => {
  const meta = {
    strategies: [{ key: "SPY_30D_95_110_COLLAR", label: "Collar 95/110", description: "", params: [] }, { key: "MINE_S", label: "My SPY", mine: true, underlying: "SPY", code_line: "SPY", description: "", params: [], created: "1" },
      { key: "MINE_Q", label: "My QQQ", mine: true, underlying: "QQQ", code_line: "QQQ", description: "", params: [], created: "2" }],
    periods: [], summary: {}, results: [], benchmark: { key: "SPY_BUY_HOLD", label: "SPY buy and hold" },
  } as unknown as OptionsMeta;
  const bounds = { SPY: { min: "2010-01-04", max: "2023-12-29" }, QQQ: { min: "2012-01-03", max: "2023-12-29" } };
  const r = (): OptionsResult => ({ strategy: { key: "x", label: "x" }, benchmark: { key: "QQQ_BUY_HOLD", label: "QQQ buy and hold" }, period: { id: "2010-2023", label: "" }, amount: 10000,
    range: { from: "2012-01-03", to: "2023-12-29", sessions: 2 }, series: { dates: ["2012-01-03", "2023-12-29"], portfolio: [10000, 20000], benchmark: [10000, 30000], drawdown: [0, 0], benchmark_drawdown: [0, 0] },
    stats: { portfolio: { end_value: 20000, total_return: 1, cagr: 0.1, years: 12, volatility: 0.15, sharpe: 0.8, max_drawdown: { depth: -0.3, peak_date: "2012-01-03", trough_date: "2012-06-01", recovery_date: null } } as Stats,
      benchmark: { end_value: 30000, total_return: 2, cagr: 0.2, years: 12, volatility: 0.2, sharpe: 0.9, max_drawdown: { depth: -0.35, peak_date: "2012-01-03", trough_date: "2012-06-01", recovery_date: null } } as Stats } });
  const select = (groups: ReturnType<typeof overlayGroups>) => html(h(ComposeResult, { result: r(), groups, can: () => true, stale: false, running: false, overlay: null, overlayLoading: false, overlayKey: "", onOverlay: noop, onRunAgain: noop, log: false, setLog: noop }));
  it("on a QQQ run: no built-ins of its own, its Mine, then SPY's buy and hold, built-ins and Mine with the ticker", () => {
    const g = overlayGroups(meta, "QQQ", "2012-01-03", "2023-12-29", bounds);
    expect(g.map((x) => x.label)).toEqual(["Mine", "SPY"]);
    expect(g[0].items.map((i) => i.text)).toEqual(["My QQQ"]);
    expect(g[1].items.map((i) => [i.key, i.text, i.label])).toEqual([["BH:SPY", "SPY buy and hold", "SPY"], ["SPY_30D_95_110_COLLAR", "Collar 95/110 \u00b7 SPY", "Collar 95/110 \u00b7 SPY"], ["MINE_S", "My SPY \u00b7 SPY", "My SPY \u00b7 SPY"]]);
    const m = select(g);
    expect(m).toContain('<optgroup label="SPY">'); expect(m).toContain("SPY buy and hold"); expect(m).toContain("Collar 95/110 \u00b7 SPY");
  });
  it("on an SPY run: its built-ins and Mine, and QQQ's only when QQQ's data covers the run's dates", () => {
    expect(overlayGroups(meta, "SPY", "2010-01-04", "2023-12-29", bounds).map((x) => x.label)).toEqual(["Strategies", "Mine"]);
    const g = overlayGroups(meta, "SPY", "2016-01-04", "2023-12-29", bounds);
    expect(g.map((x) => x.label)).toEqual(["Strategies", "Mine", "QQQ"]);
    expect(g[2].items.map((i) => i.text)).toEqual(["QQQ buy and hold", "My QQQ \u00b7 QQQ"]);
    expect(overlayGroups(meta, "QQQ", "2012-01-03", "2023-12-29", { ...bounds, SPY: null }).map((x) => x.label)).toEqual(["Mine"]); // an index with no data is not offered
  });
  it("a long overlay name is one option, and the result names QQQ as its benchmark", () => {
    const m = select(overlayGroups(meta, "QQQ", "2012-01-03", "2023-12-29", bounds));
    expect(txt(m)).toContain("QQQ"); expect(m).toContain("Overlay");
    expect(select([])).not.toContain("Overlay");
  });
});
