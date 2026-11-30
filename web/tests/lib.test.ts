import { describe, expect, it } from "vitest";
import { equalise, isEqualWeighted, totalWeight, weightsOff } from "../lib/weights";
import { cls, fd, pct, pctU, pp, usd } from "../lib/format";
import { parseParams, toParams } from "../lib/url";
import type { Form, Meta } from "../lib/types";

const meta = {
  strategies: [{ key: "hold", label: "Buy and hold", description: "", params: [] },
    { key: "rebal", label: "Rebalance", description: "", params: [{ name: "freq", label: "Rebalance", kind: "choice", default: "M", choices: [{ value: "M", label: "Monthly" }, { value: "Q", label: "Quarterly" }] }] }],
} as unknown as Meta;
const h = (id: string, weight: number) => ({ id, symbol: id.split("@")[0], name: null, weight });
const form = (over: Partial<Form> = {}): Form => ({
  holdings: [h("AAPL", 60), h("GPOR@2021-05-18", 40)], amount: 10000, period: "5Y", from: "2021-11-29", to: "2026-11-27", sessions: 1255,
  strategy: "rebal", sparams: { freq: "Q" }, bench: { id: "QQQ", symbol: "QQQ", name: null }, fee: 0, slip: 5, fill: "open", ...over,
});

describe("weights", () => {
  it("splits 100 into 2dp weights with the remainder on the first holding", () => {
    expect(equalise([h("A", 0), h("B", 0), h("C", 0)]).map((x) => x.weight)).toEqual([33.34, 33.33, 33.33]);
    expect(totalWeight(equalise([h("A", 0), h("B", 0), h("C", 0)]))).toBeCloseTo(100, 10);
    expect(equalise([h("A", 0), h("B", 0), h("C", 0), h("D", 0), h("E", 0), h("F", 0), h("G", 0)]).reduce((s, x) => s + x.weight, 0)).toBeCloseTo(100, 10);
  });
  it("knows when a portfolio is equal weighted and when the total is off", () => {
    expect(isEqualWeighted(equalise([h("A", 0), h("B", 0)]))).toBe(true);
    expect(isEqualWeighted([h("A", 60), h("B", 40)])).toBe(false);
    expect(weightsOff([h("A", 50), h("B", 49)])).toBe(true);
    expect(weightsOff([h("A", 50), h("B", 50.004)])).toBe(false);
  });
});

describe("formats", () => {
  it("uses a real minus sign, signed returns and no cents", () => {
    expect(pct(-0.1234)).toBe("\u221212.3%");
    expect(pct(1.353)).toBe("+135.3%");
    expect(pctU(-0.436)).toBe("\u221243.6%");
    expect(pctU(0.342)).toBe("34.2%");
    expect(usd(23531.4)).toBe("$23,531");
    expect(usd(-5)).toBe("\u2212$5");
    expect(pp(46.64)).toBe("+46.6 pp");
    expect(fd("2021-11-29")).toBe("29 Nov 2021");
    expect(cls(-1)).toBe("neg");
  });
});

describe("url", () => {
  it("round-trips a run, including a reused-ticker id and strategy parameters", () => {
    const sp = toParams(form(), meta, { run: true });
    expect(sp.get("h")).toBe("AAPL:60,GPOR@2021-05-18:40");
    expect(sp.get("freq")).toBe("Q");
    expect(sp.get("from")).toBe("2021-11-29"); // the resolved dates are stored, p is only a label
    const back = parseParams(new URLSearchParams(sp.toString()), meta);
    expect(back.run).toBe(true);
    expect(back.holdings).toEqual([{ id: "AAPL", weight: 60 }, { id: "GPOR@2021-05-18", weight: 40 }]);
    expect(back).toMatchObject({ from: "2021-11-29", to: "2026-11-27", period: "5Y", amount: 10000, strategy: "rebal", sparams: { freq: "Q" }, bench: "QQQ", fee: 0, slip: 5, fill: "open" });
  });
  it("omits p for custom ranges and is not a run without r=1", () => {
    const sp = toParams(form({ period: "Custom" }), meta);
    expect(sp.has("p")).toBe(false);
    expect(sp.has("r")).toBe(false);
    expect(parseParams(sp, meta).run).toBe(false);
  });
  it("ignores junk instead of crashing", () => {
    const p = parseParams(new URLSearchParams("h=AAPL:abc,;;drop table:5,msft:20,,&from=yesterday&a=x&fill=sideways&p=7Y&s=nope"), meta);
    expect(p.holdings).toEqual([{ id: "AAPL", weight: 0 }, { id: "MSFT", weight: 20 }]);
    expect(p).toMatchObject({ from: undefined, amount: undefined, fill: undefined, period: undefined });
  });
  it("caps holdings at 50", () => {
    const h51 = Array.from({ length: 60 }, (_, i) => `S${i}:1`).join(",");
    expect(parseParams(new URLSearchParams({ h: h51 }), meta).holdings).toHaveLength(50);
  });
});
