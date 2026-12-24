import { describe, expect, it } from "vitest";
import type { Leg, Preview, Spec } from "../lib/compose";
import {
  addCondition, addLeg, autoName, conditions, conditionText, domainFor, forIndex, exitRange, localCurve, MOVES, migrateV1, parseDraft, removeCondition, removeLeg, runLabel, sameSpec, savedFacts, setCondKind,
  setCondSide, setCondValue, setCore, setCoreExact, setDelta, setDte, setExitMode, setExitValue, setQtyMode, setQtyValue, setSide, setStrikeMode, setStrikePct, setType, setUnderlying, validDates,
  whyBlocked, wordDiff,
} from "../lib/compose-draft";

import collarEx from "../../api-examples/composer/preview-collar.json";
import mixEx from "../../api-examples/composer/preview-mix.json";
import pscEx from "../../api-examples/composer/preview-psc.json";
import { fits } from "./examples";

// The previews are the shared API examples (api-examples/, repo root; the API's tests keep them equal to what the API answers): the spec that was sent and the preview that came back.
const PREVIEWS = { collar: collarEx, mix: mixEx, psc: pscEx };
const load = (name: keyof typeof PREVIEWS) => ({ spec: fits<Spec>(PREVIEWS[name].sent.spec), preview: fits<Preview>(PREVIEWS[name].body) });
const buy = (type: "put" | "call", pct: number, extra: Partial<Leg> = {}): Leg => ({ side: "buy", type, strike: { pct_of_spot: pct }, qty: { per_100_shares: 1 }, ...extra });
const sell = (type: "put" | "call", pct: number, extra: Partial<Leg> = {}): Leg => ({ side: "sell", type, strike: { pct_of_spot: pct }, qty: { per_100_shares: 1 }, ...extra });
const spec = (legs: Leg[], over: Partial<Spec> = {}): Spec => ({ version: 2, core: { pct: 100 }, dte: 30, legs, when: {}, ...over });

describe("auto name (design spec, section 7)", () => {
  it("names the shapes the design lists", () => {
    expect(autoName(spec([]))).toBe("SPY only");
    expect(autoName(spec([], { core: { pct: 60 } }))).toBe("SPY 60%");
    expect(autoName(spec([buy("put", 92), sell("call", 110)]))).toBe("Collar 92/110");
    expect(autoName(spec([sell("call", 110)]))).toBe("Covered call 110");
    expect(autoName(spec([sell("call", 110, { qty: { per_100_shares: 0.4 } })]))).toBe("Partial covered call 110");
    expect(autoName(spec([buy("put", 95), sell("put", 80), sell("call", 108)]))).toBe("Put-spread collar 95/80/108");
    expect(autoName(spec([buy("put", 95)]))).toBe("Protective put 95");
    expect(autoName(spec([buy("put", 95), sell("put", 85)]))).toBe("Put spread 95/85");
    expect(autoName(spec([buy("call", 110)]))).toBe("Long call 110");
    expect(autoName(spec([buy("call", 110), buy("put", 90), buy("put", 80)]))).toBe("Custom strategy");
  });
  it("writes a delta strike as \u0394 and a name that fits the API's 40 characters", () => {
    expect(autoName(spec([buy("put", 95), { side: "sell", type: "call", strike: { delta: 0.25 }, qty: { per_100_shares: 1 } }]))).toBe("Collar 95/\u039425");
    expect(autoName(spec([buy("put", 100), sell("put", 100), sell("call", 100)])).length).toBeLessThanOrEqual(40);
  });
});

describe("editing rules", () => {
  const collar = spec([buy("put", 95, { strike: { pct_of_spot: 95, snap: "down" } }), sell("call", 110)]);
  it("clamps a strike to the price line and keeps its snap", () => {
    expect(setStrikePct(collar, 0, 92).legs[0].strike).toEqual({ pct_of_spot: 92, snap: "down" });
    expect(setStrikePct(collar, 0, 10).legs[0].strike).toEqual({ pct_of_spot: 70, snap: "down" });
    expect(setStrikePct(collar, 1, 999).legs[1].strike).toEqual({ pct_of_spot: 130 });
  });
  it("mirrors a % strike to the other side of spot when the type switches, and drops the snap", () => {
    expect(setType(collar, 0, "call").legs[0]).toMatchObject({ type: "call", strike: { pct_of_spot: 105 } });
    expect("snap" in (setType(collar, 0, "call").legs[0].strike as object)).toBe(false);
    expect(setType(collar, 0, "put")).toBe(collar);
  });
  it("sizes a sold leg per 100 shares only (budget is for bought legs)", () => {
    const budget = setQtyMode(collar, 0, "budget");
    expect(budget.legs[0].qty).toEqual({ risk_budget_pct: 1.5 });
    expect(setSide(budget, 0, "sell").legs[0].qty).toEqual({ per_100_shares: 1 });
    expect(setQtyMode(setSide(collar, 0, "sell"), 0, "budget").legs[0].qty).toEqual({ per_100_shares: 1 });
  });
  it("keeps sizes inside the controls", () => {
    expect(setQtyValue(collar, 1, 0.44).legs[1].qty).toEqual({ per_100_shares: 0.4 });
    expect(setQtyValue(collar, 1, 9).legs[1].qty).toEqual({ per_100_shares: 2 });
    expect(setQtyValue(setQtyMode(collar, 0, "budget"), 0, 99).legs[0].qty).toEqual({ risk_budget_pct: 5 });
  });
  it("takes a whole percent of SPY from the stepper and steps of 5 from the line", () => {
    expect(setCore(collar, 62).core.pct).toBe(60);
    expect(setCoreExact(collar, 62.4).core.pct).toBe(62);
    expect(setCoreExact(collar, 140).core.pct).toBe(100);
  });
  it("starts a delta leg from where it sits today, and a % leg from the strike it resolves to", () => {
    const today = { leg: 0, side: "buy", type: "put", strike: 670, strike_pct: 94.996, premium: 3.7, premium_pct: 0.52, delta: 0.168 } as const;
    expect(setStrikeMode(collar, 0, "delta", today).legs[0].strike).toEqual({ delta: 0.17 });
    expect(setStrikeMode(collar, 0, "delta").legs[0].strike).toEqual({ delta: 0.15 });
    const d = setStrikeMode(collar, 0, "delta");
    expect(setStrikeMode(d, 0, "pct", today).legs[0].strike).toEqual({ pct_of_spot: 95 });
    expect(setDelta(collar, 0, 0.9).legs[0].strike).toEqual({ delta: 0.5 });
  });
  it("adds a bought put first, then a sold call, up to four legs", () => {
    const one = addLeg(spec([]));
    expect(one.legs[0]).toMatchObject({ side: "buy", type: "put", strike: { pct_of_spot: 95 } });
    expect(addLeg(one).legs[1]).toMatchObject({ side: "sell", type: "call", strike: { pct_of_spot: 105 } });
    const four = spec([buy("put", 95), buy("put", 90), buy("put", 85), buy("put", 80)]);
    expect(addLeg(four)).toBe(four);
    expect(removeLeg(four, 1).legs.map((l) => (l.strike as { pct_of_spot: number }).pct_of_spot)).toEqual([95, 85, 80]);
  });
  it("keeps an early exit's number inside what the API takes", () => {
    // sold + profit and bought + loss stop at 90 (100 would never trigger); the others go to 500
    expect(exitRange("sell", "take_profit_pct")).toMatchObject({ max: 90, start: 50 });
    expect(exitRange("buy", "stop_loss_pct")).toMatchObject({ max: 90, start: 50 });
    expect(exitRange("sell", "stop_loss_pct")).toMatchObject({ max: 500, start: 100 });
    expect(exitRange("buy", "take_profit_pct")).toMatchObject({ max: 500, start: 100 });
    const tp = setExitMode(collar, 1, "take_profit_pct");
    expect(tp.legs[1].exit).toEqual({ type: "take_profit_pct", pct: 50 });
    expect(setExitValue(tp, 1, 300).legs[1].exit).toEqual({ type: "take_profit_pct", pct: 90 });
    expect(setSide(setExitValue(setExitMode(collar, 0, "take_profit_pct"), 0, 300), 0, "sell").legs[0].exit).toEqual({ type: "take_profit_pct", pct: 90 });
    expect(setExitMode(collar, 0, "stop_loss_pct").legs[0].exit).toEqual({ type: "stop_loss_pct", pct: 50 });
  });
  it("closes at no more than dte-1 days left, also when the expiry changes", () => {
    const c = setExitMode(collar, 0, "close_at_dte");
    expect(c.legs[0].exit).toEqual({ type: "close_at_dte", dte: 7 });
    expect(setExitValue(c, 0, 99).legs[0].exit).toEqual({ type: "close_at_dte", dte: 29 });
    expect(setDte(setExitValue(c, 0, 25), 21).legs[0].exit).toEqual({ type: "close_at_dte", dte: 20 });
  });
});

describe("conditions: at most one of each kind", () => {
  it("adds the trend first, then volatility, then no more", () => {
    const a = addCondition(spec([]));
    expect(a.when).toEqual({ vs_sma: { side: "above", days: 200 } });
    const b = addCondition(a);
    expect(b.when).toEqual({ vs_sma: { side: "above", days: 200 }, iv: { side: "below", pct: 25 } });
    expect(addCondition(b)).toBe(b);
    expect(conditions(b.when).map((c) => c.kind)).toEqual(["sma", "iv"]);
    expect(removeCondition(b, "sma").when).toEqual({ iv: { side: "below", pct: 25 } });
    expect(addCondition(removeCondition(b, "sma")).when.vs_sma).toBeDefined();
  });
  it("switches kind (keeping above/below) unless the other kind is taken", () => {
    const a = setCondSide(addCondition(spec([])), "sma", "below");
    expect(setCondKind(a, "sma", "iv").when).toEqual({ iv: { side: "below", pct: 25 } });
    const both = addCondition(a);
    expect(setCondKind(both, "sma", "iv")).toBe(both);
  });
  it("keeps the volatility between 8 and 60", () => {
    const s = addCondition(addCondition(spec([])));
    expect(setCondValue(s, "iv", 3).when.iv!.pct).toBe(8);
    expect(setCondValue(s, "iv", 99).when.iv!.pct).toBe(60);
    expect(setCondValue(s, "sma", 50).when.vs_sma!.days).toBe(50);
  });
});

describe("the shape", () => {
  // The client's own curve must be the API's, from what a preview says about each leg: that is what the drag draws before the API answers.
  it.each(["collar", "psc", "mix"] as const)("draws %s as the API does (the shared example of its preview)", (name) => {
    const { spec: s, preview } = load(name);
    const mine = localCurve(s, preview.legs)!;
    expect(mine).toHaveLength(121);
    // a % strike is taken as typed (95), the API's is the listed whole-dollar strike (94.996): that is the whole gap, under 0.05% of capital
    mine.forEach((v, i) => expect(Math.abs(v - preview.curve[i].pnl)).toBeLessThan(5e-4));
    expect(MOVES[0]).toBe(-0.3); expect(MOVES[120]).toBe(0.3);
  });
  it("gives up when the legs changed since the preview", () => {
    const { spec: s, preview } = load("collar");
    expect(localCurve(addLeg(s), preview.legs)).toBeNull();
  });
  it("moves the curve when a strike moves (a lower put is cheaper, so the floor is lower)", () => {
    const { spec: s, preview } = load("collar");
    const a = localCurve(s, preview.legs)!, b = localCurve(setStrikePct(s, 0, 85), preview.legs)!;
    expect(Math.min(...b)).toBeLessThan(Math.min(...a));
  });
  it("snaps the y range to +-10, 20 or 30% (then 50, 100, 200) and only widens when the shape outgrows it", () => {
    expect(domainFor([-0.054, 0.096])).toBe(0.1);
    expect(domainFor([-0.0801, 0.1004])).toBe(0.2);
    expect(domainFor([-0.25, 0.1])).toBe(0.3);
    expect(domainFor([-0.3, 0.45])).toBe(0.5);
    expect(domainFor([0, 5])).toBe(2);
  });
});

describe("the sentence's changed words", () => {
  const marked = (p: { text: string; changed: boolean }[]) => p.filter((x) => x.changed).map((x) => x.text);
  it("marks the words that are new, and nothing else", () => {
    const d = wordDiff("Hold SPY. Every 30 days, buy a put 5% below and sell a call 10% above.", "Hold SPY. Every 30 days, buy a put 8% below and sell a call 10% above.");
    expect(d).toEqual([{ text: "Hold SPY. Every 30 days, buy a put ", changed: false }, { text: "8%", changed: true }, { text: " below and sell a call 10% above.", changed: false }]);
    expect(d.map((x) => x.text).join("")).toBe("Hold SPY. Every 30 days, buy a put 8% below and sell a call 10% above.");
  });
  it("marks each changed word when a change recurs (switching the index), not the span between the first and the last", () => {
    const a = "Hold SPY. Every 30 days, buy a put 5% below and sell a call 10% above, only when SPY is above its 50-day average.";
    const b = a.replaceAll("SPY", "QQQ");
    const d = wordDiff(a, b);
    expect(marked(d)).toEqual(["QQQ.", "QQQ"]);
    expect(d.map((x) => x.text).join("")).toBe(b);
    expect(d[0]).toEqual({ text: "Hold ", changed: false });
  });
  it("marks nothing the first time, or when nothing changed, or when words were only removed", () => {
    expect(wordDiff(null, "a b")).toEqual([{ text: "a b", changed: false }]);
    expect(wordDiff("a b", "a b")).toEqual([{ text: "a b", changed: false }]);
    expect(wordDiff("a b c", "a c")).toEqual([{ text: "a c", changed: false }]);
  });
  it("marks a longer ending", () => {
    expect(wordDiff("Hold SPY.", "Hold SPY. Every 30 days, buy a put 5% below.")).toEqual([{ text: "Hold SPY. ", changed: false }, { text: "Every 30 days, buy a put 5% below.", changed: true }]);
  });
  it("marks a changed first word without leaving a stray space", () => {
    expect(wordDiff("x y", "z y")).toEqual([{ text: "z", changed: true }, { text: " y", changed: false }]);
  });
});

describe("the index", () => {
  const qqq = (s: Spec): Spec => setUnderlying(s, "QQQ");
  it("switching keeps the whole spec and names QQQ in the words", () => {
    const s = spec([buy("put", 95), sell("call", 110)], { when: { vs_sma: { side: "above", days: 50 } } });
    const q = qqq(s);
    expect(q).toEqual({ ...s, underlying: "QQQ" });
    expect(setUnderlying(q, "QQQ")).toBe(q);
    expect(conditionText(conditions(q.when)[0], "QQQ")).toBe("QQQ above its 50-day average");
    expect(autoName(qqq(spec([])))).toBe("QQQ only");
    expect(autoName(qqq(spec([], { core: { pct: 60 } })))).toBe("QQQ 60%");
    expect(autoName(qqq(spec([buy("put", 95), sell("call", 110)])))).toBe("Collar 95/110");
    expect(savedFacts(qqq(spec([], { core: { pct: 60 } })))).toEqual([["Holding", "60% QQQ"], ["Only when", "Always"]]);
    expect(savedFacts(qqq(s)).at(-1)).toEqual(["Only when", "QQQ above its 50-day average"]);
  });
  it("a template is SPY's spec put on the chosen index as a fresh object", () => {
    const t = spec([buy("put", 95)]);
    const d = forIndex(t, "QQQ");
    expect(d.underlying).toBe("QQQ"); expect(d.legs).toEqual(t.legs); expect(d.legs).not.toBe(t.legs); expect(t.underlying).toBeUndefined();
  });
  it("a stored draft with an unknown index is junk; QQQ is read as it is", () => {
    const raw = (u: unknown) => JSON.stringify({ spec: { ...spec([]), underlying: u }, period: "2020" });
    expect(parseDraft(raw("QQQ"))?.spec.underlying).toBe("QQQ");
    expect(parseDraft(raw("IWM"))).toBeNull();
  });
  it("labels Run by the chip's own label", () => {
    expect(runLabel("2010-2023", null, "2012\u201323")).toBe("Run 2012\u201323");
    expect(runLabel("2010-2023", { from: "2015-03-02", to: "2019-12-31" }, "2012\u201323")).toBe("Run 2015\u201319");
  });
});

describe("facts and dates", () => {
  it("says the first fact that stops Run, with its leg", () => {
    expect(whyBlocked([{ leg: 1, text: "Needs 100 shares per short call", blocking: true }])).toEqual(["Needs 100 shares per short call", "leg 2"]);
    expect(whyBlocked([{ leg: 0, text: "Sized per 100 shares \u00b7 none held", blocking: true }])).toEqual(["Sized per 100 shares", "none held", "leg 1"]);
    expect(whyBlocked([{ leg: null, text: "nothing to run: hold some SPY or add a leg.", blocking: true }])).toEqual(["nothing to run: hold some SPY or add a leg"]);
    expect(whyBlocked([{ leg: 0, text: "Costs about 6%", blocking: false }])).toBeNull();
  });
  it("accepts custom dates inside the data and at least 30 days apart", () => {
    expect(validDates({ from: "2015-01-02", to: "2019-12-31" }, "2010-01-04", "2023-12-29", 30)).toBe(true);
    expect(validDates({ from: "2019-12-31", to: "2015-01-02" }, "2010-01-04", "2023-12-29", 30)).toBe(false);
    expect(validDates({ from: "2015-01-02", to: "2015-01-20" }, "2010-01-04", "2023-12-29", 30)).toBe(false);
    expect(validDates({ from: "2009-12-01", to: "2015-01-20" }, "2010-01-04", "2023-12-29", 30)).toBe(false);
    expect(validDates({ from: "", to: "2015-01-20" }, "2010-01-04", "2023-12-29", 30)).toBe(false);
  });
  it("labels Run with the period or the custom years", () => {
    expect(runLabel("2010-2023", null)).toBe("Run 2010\u201323");
    expect(runLabel("2020", null)).toBe("Run 2020");
    expect(runLabel("2010-2023", { from: "2015-03-02", to: "2019-12-31" })).toBe("Run 2015\u201319");
    expect(runLabel("2010-2023", { from: "2019-03-02", to: "2019-12-31" })).toBe("Run 2019");
  });
});

describe("same strategy, saved facts, the stored draft", () => {
  it("ignores the name and the order of keys", () => {
    expect(sameSpec({ ...spec([buy("put", 95)]), name: "A" }, { ...spec([buy("put", 95)]), name: "B" })).toBe(true);
    expect(sameSpec(spec([buy("put", 95)]), spec([buy("put", 94)]))).toBe(false);
  });
  it("lists a saved strategy's settings as the design words them", () => {
    const s = spec([buy("put", 90), sell("call", 115, { qty: { per_100_shares: 0.4 } })], { when: { vs_sma: { side: "above", days: 200 } } });
    expect(savedFacts(s)).toEqual([["Holding", "100% SPY"], ["Buy put", "90% \u00b7 1 per 100"], ["Sell call", "115% \u00b7 0.4 per 100"], ["Days to expiry", "30"], ["Only when", "SPY above its 200-day average"]]);
    expect(savedFacts(spec([], { core: { pct: 60 } }))).toEqual([["Holding", "60% SPY"], ["Only when", "Always"]]);
  });
  it("reads a stored draft back, and refuses anything that could crash the page", () => {
    const d = { spec: spec([buy("put", 95)]), from: null, savedId: "MINE_AAAAAAAA", savedName: "x", period: "2020", custom: { from: "2015-01-02", to: "2019-12-31" } };
    expect(parseDraft(JSON.stringify(d))).toMatchObject({ savedId: "MINE_AAAAAAAA", period: "2020", custom: { from: "2015-01-02", to: "2019-12-31" } });
    for (const junk of [null, "", "{", "[]", '{"spec":1}', JSON.stringify({ spec: { ...d.spec, legs: "x" } }), JSON.stringify({ spec: { ...d.spec, legs: [null] } }),
      JSON.stringify({ spec: { ...d.spec, when: [] } }), JSON.stringify({ spec: { ...d.spec, core: null } })]) expect(parseDraft(junk as string | null)).toBeNull();
    expect(parseDraft(JSON.stringify({ spec: d.spec, custom: { from: 1 } }))?.custom).toBeNull();
  });
  it("reads a draft stored by the version-1 page as version 2 on SPY, and nothing else is renamed", () => {
    const old = { version: 1, name: "x", core: { spy_pct: 60 }, dte: 30, legs: [buy("put", 95)], when: { spy_vs_sma: { side: "above", days: 50 }, iv: { side: "below", pct: 25 } } };
    const d = parseDraft(JSON.stringify({ spec: old, from: null, savedId: "MINE_AAAAAAAA", savedName: "x", period: "2020", custom: null }));
    expect(d?.spec).toEqual({ version: 2, underlying: "SPY", name: "x", core: { pct: 60 }, dte: 30, legs: [buy("put", 95)], when: { vs_sma: { side: "above", days: 50 }, iv: { side: "below", pct: 25 } } });
    expect(d?.savedId).toBe("MINE_AAAAAAAA");
    expect(migrateV1({ version: 2, core: { pct: 1 } })).toEqual({ version: 2, core: { pct: 1 } });   // version 2 passes through
    expect(parseDraft(JSON.stringify({ spec: { ...old, core: { spy_pct: "x" } } }))).toBeNull();      // a broken old draft is still refused
  });
  it("refuses a stored spec whose leg is the wrong shape (the page formats every number in it)", () => {
    const leg = { side: "buy", type: "put", strike: { pct_of_spot: 95 }, qty: { per_100_shares: 1 } };
    const mk = (over: object, when: object = {}) => JSON.stringify({ spec: { version: 2, core: { pct: 100 }, dte: 30, legs: [{ ...leg, ...over }], when } });
    expect(parseDraft(mk({}))).not.toBeNull();
    expect(parseDraft(mk({ strike: { delta: 0.25 }, qty: { risk_budget_pct: 1.5 }, exit: { type: "take_profit_pct", pct: 50 } }))).not.toBeNull();
    for (const bad of [{ strike: {} }, { strike: { pct: 95 } }, { strike: { delta: "x" } }, { strike: { pct_of_spot: null } }, { qty: {} }, { qty: { per_100_shares: "1" } },
      { side: "hold" }, { type: "future" }, { exit: {} }, { exit: { type: "take_profit_pct" } }, { exit: "expiry" }]) expect(parseDraft(mk(bad)), JSON.stringify(bad)).toBeNull();
    expect(parseDraft(mk({}, { iv: { side: "above" } }))).toBeNull();
    expect(parseDraft(mk({}, { vs_sma: { side: "up", days: 50 } }))).toBeNull();
    expect(parseDraft(mk({}, { iv: { side: "below", pct: 30 }, vs_sma: { side: "above", days: 200 } }))).not.toBeNull();
    expect(parseDraft(JSON.stringify({ spec: { version: 2, core: { pct: 100 }, dte: "30", legs: [], when: {} } }))).toBeNull();
  });
});
