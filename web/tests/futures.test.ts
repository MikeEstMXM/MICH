import { createElement as h } from "react";
import { renderToStaticMarkup as html } from "react-dom/server";
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Board, Closes, Detail, Front, Market } from "../lib/futures";
import {
  day, dayIn, dir, expiryRows, find, FuturesError, funds, getBoard, getCloses, getDetail, getFront, HEADING, hitSub, in32, layout, month, num, ordinal, pct, points, price,
  priceLabel, priceSub, signed, subOf,
} from "../lib/futures";
import { Group, PriceRow, TrendCols, TrendMark, TrendRow, type ListContext } from "../components/futures/Rows";
import { Lengths } from "../components/futures/Lengths";
import { FuturesPage } from "../components/futures/FuturesPage";
import { OptionsBar } from "../components/OptionsBar";
import { DEFAULT_LENGTHS, trendOf } from "../lib/futures-trend";
import { fits, replay } from "./examples";
import boardEx from "../../api-examples/futures/board.json";
import boardUnavailableEx from "../../api-examples/futures/board-unavailable.json";
import marketEx from "../../api-examples/futures/market.json";
import marketSingleEx from "../../api-examples/futures/market-single.json";
import marketUnknownEx from "../../api-examples/futures/market-unknown.json";
import frontEx from "../../api-examples/futures/front.json";
import frontNoneEx from "../../api-examples/futures/front-none.json";
import closesEx from "../../api-examples/futures/closes.json";
import closesUnavailableEx from "../../api-examples/futures/closes-unavailable.json";
import unauthorizedEx from "../../api-examples/errors/unauthorized.json";

afterEach(() => vi.unstubAllGlobals());
const noop = () => {};
const txt = (markup: string) => markup.replace(/<[^>]+>/g, " ").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();
const board = fits<Board>(boardEx.body);

/** A market of the board with what a test needs to vary. */
const mk = (symbol: string, over: Partial<Market> = {}): Market => ({
  symbol, name: `Market ${symbol}`, group: "Stocks", subgroup: "US indexes", etf: null, main: null, relation: null, headline: false, currency: "USD", unit: "index points", decimals: 2,
  contract: `${symbol}H27`, expiry: "2027-03", price: 100.25, date: "2026-12-23", change: 1.5, change_pct: 1.52, volume: 1000, open_interest: null, expiries: 3, ...over,
});
function doc(markets: Market[], headline: [string, string][] = [], over: Partial<Board> = {}): Board {
  return { schema: 1, as_of: "2026-12-23", positioning_as_of: "2026-12-21", version: "0123456789abcdef", groups: ["Stocks", "Bonds", "Commodities", "Others"],
    headline: headline.map(([symbol, group]) => ({ symbol, group })), markets, ...over };
}

describe("formats", () => {
  it("prices: separator, the market's decimals, the real minus", () => {
    expect(num(7441.5, 2)).toBe("7,441.50");
    expect(num(50484, 0)).toBe("50,484");
    expect(num(105.890625, 3)).toBe("105.891");
    expect(num(0.0062195, 7)).toBe("0.0062195");
    expect(num(-37.63, 2)).toBe("\u221237.63");
    expect(num(-0.001, 2)).toBe("0.00");           // a value that rounds to zero has no sign
    expect(price(null, 2)).toBe("\u2014");
  });
  it("changes: the sign always leads, zero has none, percentages have two decimals", () => {
    expect(signed(58, 2)).toBe("+58.00");
    expect(signed(-3.05, 2)).toBe("\u22123.05");
    expect(signed(0, 2)).toBe("0.00");
    expect(signed(-0.004, 2)).toBe("0.00");
    expect(signed(-0.000009, 7)).toBe("\u22120.0000090");
    expect(pct(0.786)).toBe("+0.79%");
    expect(pct(-0.004)).toBe("0.00%");
    expect(pct(null)).toBe("\u2014");
  });
  it("direction: by the sign once rounded; zero and missing are not coloured", () => {
    expect(dir(58, 2)).toBe("pos");
    expect(dir(-0.2, 1)).toBe("neg");
    expect(dir(0.004, 2)).toBe("zero");
    expect(dir(null, 2)).toBe("none");
  });
  it("Treasuries in 32nds", () => {
    expect(in32(105.890625)).toBe("105-28.5");
    expect(in32(101.72265625)).toBe("101-23.125");
    expect(in32(110.5)).toBe("110-16");
    expect(in32(100)).toBe("100-00");
  });
  it("dates and months", () => {
    expect(day("2026-12-23")).toBe("23 Dec");
    expect(day("2026-12-23", true)).toBe("23 Dec 2026");
    expect(dayIn("2025-12-23", "2026-12-23")).toBe("23 Dec 2025");   // another year keeps its year
    expect(dayIn("2026-12-22", "2026-12-23")).toBe("22 Dec");
    expect(month("2027-03")).toBe("Mar 2027");
  });
  it("funds: one decimal, ordinals clamped to 1..99, the change in points", () => {
    const p = { side: "long", net_pct: 48.02, percentile: 77.2, change_pts: 14.38, report_date: "2026-12-21", participant: "Asset Manager" };
    expect(funds(p)).toBe("long 48.0%");
    expect(funds({ ...p, side: "short", net_pct: -3.44 })).toBe("short 3.4%");
    expect(points(14.38)).toBe("+14.4 pts");
    expect(points(-47.33)).toBe("\u221247.3 pts");
    expect([0, 1, 2, 3, 4, 11, 12, 13, 21, 99, 100, 77.2].map(ordinal)).toEqual(["1st", "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "99th", "99th", "77th"]);
  });
  it("the code line's subgroup: Unidentified shows nothing and Other shows its group", () => {
    expect(subOf({ group: "Others", subgroup: "Unidentified" })).toBeNull();
    expect(subOf({ group: "Commodities", subgroup: "Other" })).toBe("Commodities");
    expect(subOf({ group: "Stocks", subgroup: "US indexes" })).toBe("US indexes");
  });
  it("a Prices row's note and label: contract month, plus the date when the price is older than the board's", () => {
    const m = mk("ES", { name: "S&P 500", price: 7441.5, change: 58, change_pct: 0.786 });
    expect(priceSub(m, "2026-12-23")).toEqual(["ES", "Mar 2027"]);
    expect(priceSub({ ...m, date: "2026-12-22" }, "2026-12-23")).toEqual(["ES", "Mar 2027", "22 Dec"]);
    expect(priceLabel(m, "2026-12-23")).toBe("S&P 500, Mar 2027, 7,441.50, +58.00, +0.79%");
    expect(priceLabel({ ...m, date: "2025-12-22" }, "2026-12-23")).toBe("S&P 500, Mar 2027, 7,441.50, +58.00, +0.79%, 22 Dec 2025");
  });
});

describe("where each market sits", () => {
  const es = mk("ES", { name: "S&P 500", etf: "SPY", headline: true });
  it("headline first in the data's order, then 'more' by subgroup A-Z; a smaller listing sits under its main market", () => {
    const d = doc([es, mk("NQ", { headline: true }), mk("MES", { main: "ES", relation: "micro" }), mk("RTY", { name: "Russell" }), mk("EW", { name: "Midcap", subgroup: "US sectors" }),
      mk("ZN", { group: "Bonds", subgroup: "US Treasuries", headline: true })], [["NQ", "Stocks"], ["ES", "Stocks"], ["ZN", "Bonds"]]);
    const lay = layout(d);
    const stocks = lay.groups[0];
    expect(stocks.head.map((m) => m.symbol)).toEqual(["NQ", "ES"]);
    expect(stocks.more).toBe(2);
    expect(stocks.subs.map((s) => [s.name, s.rows.map((r) => r.symbol)])).toEqual([["US indexes", ["RTY"]], ["US sectors", ["EW"]]]);
    expect(lay.kids.get("ES")?.map((m) => m.symbol)).toEqual(["MES"]);
    expect(lay.home("MES")).toBe("ES");
    expect(lay.mains.map((m) => m.symbol).sort()).toEqual(["ES", "EW", "NQ", "RTY", "ZN"]);
  });
  it("a listing whose main market is missing, or whose main links loop, keeps its own row", () => {
    const lay = layout(doc([mk("MES", { main: "ES" }), mk("A", { main: "B" }), mk("B", { main: "A" })]));
    expect(lay.groups[0].main.map((m) => m.symbol).sort()).toEqual(["A", "B", "MES"]);
    expect(lay.kids.size).toBe(0);
  });
  it("a main of a main resolves to the root; a headline market is never a smaller listing", () => {
    const lay = layout(doc([mk("ES", { headline: true }), mk("MES", { main: "ES" }), mk("M2", { main: "MES" }), mk("NQ", { main: "ES", headline: true })], [["ES", "Stocks"], ["NQ", "Stocks"]]));
    expect(lay.home("M2")).toBe("ES");
    expect(lay.home("NQ")).toBe("NQ");
  });
  it("a group or subgroup the data adds later appears after the known ones; a group called 'constructor' is just a group", () => {
    const lay = layout(doc([mk("X", { group: "Metals-and-more", subgroup: "Odd things" }), mk("Y", { group: "constructor", subgroup: "toString" }), mk("Z", { group: "Others", subgroup: "Unidentified" }), mk("V", { group: "Others", subgroup: "Currencies" }),
      mk("W", { subgroup: "Weird" })]));
    expect(lay.groups.map((g) => g.name)).toEqual(["Stocks", "Bonds", "Commodities", "Others", "Metals-and-more", "constructor"]);
    expect(lay.groups[0].subs.map((s) => s.label)).toEqual(["Weird"]);
    expect(lay.groups[3].subs.map((s) => s.label)).toEqual(["Currencies", "Other"]);   // Unidentified comes last in Others, shown as Other
    expect(lay.groups[5].noun).toBe("markets");
  });
  it("every market on the example board has exactly one place", () => {
    const lay = layout(board);
    const placed = [...lay.mains.map((m) => m.symbol), ...[...lay.kids.values()].flat().map((m) => m.symbol)];
    expect(placed.sort()).toEqual(board.markets.map((m) => m.symbol).sort());
  });
});

describe("search", () => {
  const d = doc([mk("ES", { name: "S&P 500", etf: "SPY", headline: true }), mk("MES", { name: "Micro S&P 500", main: "ES" }), mk("ESG", { name: "S&P ESG" }), mk("GC", { name: "Gold", etf: "GLD" }),
    mk("SI", { name: "Silver (mini)", etf: "SLV" })], [["ES", "Stocks"]]);
  const lay = layout(d);
  const order = (q: string) => find(d, lay, q).map((m) => m.symbol);
  it("ranks exact code, exact ETF, code prefix, ETF prefix, a word of the name, then the name containing it", () => {
    expect(order("es")).toEqual(["ES", "ESG"]);              // exact code, then a code prefix
    expect(order("spy")).toEqual(["ES"]);
    expect(order("gl")).toEqual(["GC", "SI"].filter((s) => s === "GC"));
    expect(order("s&p")).toEqual(["ES", "ESG", "MES"]);       // a word of the name; ties: main listings first, the smaller one last
    expect(order("p 50")).toEqual(["ES", "MES"]);             // the name containing it
    expect(find(doc([mk("ZN", { name: "10-year Treasury note" })]), layout(doc([mk("ZN", { name: "10-year Treasury note" })])), "10 year").map((m) => m.symbol)).toEqual(["ZN"]);
  });
  it("name words split on spaces and ( ) , / & . -", () => {
    expect(order("mini")).toEqual(["SI"]);
    expect(order("p")).toContain("ES");
    expect(order("(")).toEqual([]);
    expect(order("zzz")).toEqual([]);
    expect(order("   ")).toEqual([]);
  });
  it("a smaller listing says what it is with; a main market its ETF and subgroup", () => {
    expect(hitSub(lay.by.get("MES")!, lay)).toEqual(["with S&P 500"]);
    expect(hitSub(lay.by.get("ES")!, lay)).toEqual(["SPY", "US indexes"]);
    expect(hitSub(mk("Q", { subgroup: "Unidentified" }), lay)).toEqual([]);
  });
});

describe("an open market's expiries", () => {
  it("up to 15 show in full; more show the first 12 and a button for all of them", () => {
    const rows = (n: number) => Array.from({ length: n }, (_, i) => i);
    expect(expiryRows(rows(1), false)).toEqual({ shown: [0], toggle: false });
    expect(expiryRows(rows(15), false).shown).toHaveLength(15);
    expect(expiryRows(rows(15), false).toggle).toBe(false);
    expect(expiryRows(rows(16), false)).toMatchObject({ toggle: true, shown: rows(12) });
    expect(expiryRows(rows(49), true).shown).toHaveLength(49);
  });
});

describe("rows", () => {
  const es = mk("ES", { name: "S&P 500", price: 7441.5, change: 58, change_pct: 0.786 });
  it("a Prices row leads with the price; the change is coloured by its sign", () => {
    const out = html(h(PriceRow, { m: es, asOf: "2026-12-23", onOpen: noop }));
    expect(out).toContain('class="px">7,441.50<');
    expect(out).toContain('class="ch pos">+58.00<span class="pc">+0.79%</span>');
    expect(out).toContain('aria-label="S&amp;P 500, Mar 2027, 7,441.50, +58.00, +0.79%"');
    expect(txt(out)).toBe("S&P 500 7,441.50 ES · Mar 2027 +58.00 +0.79%");
    expect(html(h(PriceRow, { m: { ...es, change: -3.05, change_pct: -0.04 }, asOf: "2026-12-23", onOpen: noop }))).toContain('class="ch neg">\u22123.05');
    expect(html(h(PriceRow, { m: { ...es, change: 0, change_pct: 0 }, asOf: "2026-12-23", onOpen: noop }))).toContain('class="ch zero">0.00<span class="pc">0.00%</span>');
    expect(html(h(PriceRow, { m: { ...es, change: null, change_pct: null }, asOf: "2026-12-23", onOpen: noop }))).toContain('class="ch none">\u2014');
  });
  it("the open market's row is marked; an older price carries its date", () => {
    expect(html(h(PriceRow, { m: es, asOf: "2026-12-23", current: true, onOpen: noop }))).toContain('aria-current="true"');
    expect(txt(html(h(PriceRow, { m: { ...es, date: "2026-12-22" }, asOf: "2026-12-23", onOpen: noop })))).toContain("ES · Mar 2027 · 22 Dec");
  });
  it("a Trend row: the arrow, the name, how far the close is from each average; a dash where there are not enough closes", () => {
    const close = Array.from({ length: 60 }, (_, i) => 100 + i);
    const read = trendOf(close, DEFAULT_LENGTHS);
    const out = html(h(TrendRow, { m: es, read, lengths: DEFAULT_LENGTHS, onOpen: noop }));
    expect(out).toContain('class="tr up"');
    expect(txt(out)).toBe("S&P 500 +6.35% +18.22% ES");
    expect(out).toContain('aria-label="S&amp;P 500, trend up, 20-day +6.35%, 50-day +18.22%"');
    const short = html(h(TrendRow, { m: es, read: trendOf(close.slice(0, 30), DEFAULT_LENGTHS), lengths: DEFAULT_LENGTHS, onOpen: noop }));
    expect(short).toContain('class="tr none"');
    expect(short).toContain('class="n db none">\u2014<');
    expect(short).toContain('aria-label="S&amp;P 500, no trend, 20-day +');
    expect(html(h(TrendMark, { trend: "down", word: true }))).toContain('<span class="w">down</span>');
  });
  it("the column heads follow the lengths", () => {
    expect(txt(html(h(TrendCols, { lengths: { s: 25, l: 120 } })))).toBe("vs 25-day vs 120-day");
  });
});

describe("a group", () => {
  const lay = layout(board);
  const reads = new Map(board.markets.map((m) => [m.symbol, trendOf(Array.from({ length: 80 }, (_, i) => 100 + (m.symbol === "GC" ? -i : i)), DEFAULT_LENGTHS)]));
  const ctx = (over: Partial<ListContext> = {}): ListContext => ({ view: "prices", asOf: board.as_of, lay, lengths: DEFAULT_LENGTHS, reads, moreOpen: new Set(), currentRow: null, onMore: noop, onOpen: noop, ...over });
  it("Prices: the headline rows, and no column heads or tally", () => {
    const out = html(h(Group, { g: lay.groups[0], ctx: ctx() }));
    expect(txt(out)).toContain("Stocks S&P 500");
    expect(out).not.toContain("tcols");
    expect(out).not.toContain("tally");
  });
  it("Trend: the column heads and a tally of the group's main listings, a smaller listing left out", () => {
    const out = html(h(Group, { g: lay.groups[0], ctx: ctx({ view: "trend" }) }));
    expect(out).toContain("vs 20-day");
    expect(txt(out)).toContain("1 up \u00b7 0 flat \u00b7 0 down");    // ES only: MES is a smaller listing of it
    expect(txt(html(h(Group, { g: lay.groups[2], ctx: ctx({ view: "trend" }) })))).toContain("0 up \u00b7 0 flat \u00b7 1 down");
  });
  it("the rows of a closed 'more' are not rendered at all; an open one has them under their subgroup", () => {
    const d = doc([mk("ES", { headline: true }), mk("RTY", { name: "Russell" })], [["ES", "Stocks"]]);
    const l = layout(d);
    const closed = html(h(Group, { g: l.groups[0], ctx: ctx({ lay: l }) }));
    expect(closed).toContain("1 more stocks");
    expect(closed).not.toContain("Russell");
    const open = html(h(Group, { g: l.groups[0], ctx: ctx({ lay: l, moreOpen: new Set(["Stocks"]) }) }));
    expect(txt(open)).toContain("US indexes Russell");
  });
  it("the bar's fourth tab is futures, and no page names sentiment", () => {
    const bar = html(h(OptionsBar, { current: "futures", theme: "light", flipTheme: noop }));
    expect(bar).toContain('<a href="/options/futures" aria-current="page">futures</a>');
    expect(bar.toLowerCase()).not.toContain("sentiment");
  });
});

describe("the lengths control", () => {
  const view = (lengths = DEFAULT_LENGTHS, max = 249) => html(h(Lengths, { lengths, max, tally: { up: 13, flat: 53, down: 41 }, onChange: noop }));
  it("labels, the values, the presets that fit with the current one pressed, and the tally", () => {
    const out = view();
    expect(txt(out)).toBe("Short average 20 days Long average 50 days 10/30 20/50 50/200 13 up \u00b7 53 flat \u00b7 41 down");
    expect(out).toContain('aria-label="Short average: one day shorter"');
    expect(out).toContain('aria-label="Long average: one day longer"');
    expect(out).toContain('aria-valuetext="20 days"');
    expect(out.match(/aria-pressed="true"/g)).toHaveLength(1);
    expect(out).toMatch(/aria-pressed="true">20\/50</);
    expect(txt(view(DEFAULT_LENGTHS, 120))).not.toContain("50/200");   // a preset that does not fit the data is not offered
  });
  it("the steppers stop at the limits: short at 2 and below long, long at the maximum and above short", () => {
    const stepper = (out: string, label: string) => new RegExp(`<button[^>]*aria-label="${label}"([^>]*)>`).exec(out)?.[0] ?? "";
    let out = view({ s: 2, l: 50 });
    expect(stepper(out, "Short average: one day shorter")).toContain("disabled");
    expect(stepper(out, "Short average: one day longer")).not.toContain("disabled");
    out = view({ s: 49, l: 50 });
    expect(stepper(out, "Short average: one day longer")).toContain("disabled");
    expect(stepper(out, "Long average: one day shorter")).toContain("disabled");
    out = view({ s: 20, l: 249 });
    expect(stepper(out, "Long average: one day longer")).toContain("disabled");
  });
  it("the slider shows where the other length sits (short: up to long - 1; long: from short + 1)", () => {
    const out = view({ s: 20, l: 50 });
    const vars = [...out.matchAll(/--v:([\d.]+)%;--lim:([\d.]+)%/g)].map((m) => [Number(m[1]), Number(m[2])]);
    expect(vars).toHaveLength(2);
    expect(vars[0][0]).toBeLessThan(vars[0][1]);      // short: its value is left of the limit (long - 1)
    expect(vars[1][0]).toBeGreaterThan(vars[1][1]);   // long: its value is right of the limit (short + 1)
    expect(vars[0][1]).toBeCloseTo(vars[1][0], -1);   // and the two limits sit where the other value is
  });
});

describe("the page's words", () => {
  it("the title is the same in the loading state, and the page names no verdict, warning or source", () => {
    for (const view of ["prices", "trend"] as const) {
      const out = html(h(FuturesPage, { view }));
      expect(txt(out)).toContain(HEADING);
      expect(HEADING).toBe("Market futures");
      for (const w of ["risk", "safety", "lean", "warning", "preliminary", "final", "caveat", "disclaimer", "FinzData", "Yahoo", "MarketParquet", "sentiment"]) expect(out.toLowerCase(), w).not.toContain(w.toLowerCase());
    }
  });
});

describe("the clients (the shared examples)", () => {
  it("the board, a market, its front series and the closes fit the types and are asked for at the addresses the examples say", async () => {
    expect(await replay(boardEx, () => getBoard())).toEqual(boardEx.body);
    const d = fits<Detail>(marketEx.body);
    expect(await replay(marketEx, () => getDetail("ES"))).toEqual(d);
    expect(fits<Detail>(marketSingleEx.body).front).toBeNull();
    expect(await replay(frontEx, () => getFront("ES"))).toEqual(frontEx.body);
    expect(await replay(closesEx, () => getCloses())).toEqual(closesEx.body);
    const f = fits<Front>(frontEx.body), c = fits<Closes>(closesEx.body);
    expect(f.dates).toHaveLength(f.close.length);
    expect(c.markets.every((m) => m.dates.length === m.close.length)).toBe(true);
    expect(d.front).toEqual({ first: f.dates[0], last: f.dates[f.dates.length - 1] });
  });
  it("the example detail documents agree with the board: the same names, decimals and most active contract", () => {
    const m = board.markets.find((x) => x.symbol === "ES")!, d = fits<Detail>(marketEx.body);
    expect([d.name, d.decimals, d.most_active, d.expiries[0].price]).toEqual([m.name, m.decimals, m.contract, m.price]);
    expect(d.expiries).toHaveLength(m.expiries);
    expect(Object.keys(d.curve.contracts)).toEqual(d.expiries.map((e) => e.contract));
  });
  it("401 is signed out; the API's own 503 is 'no data yet'; anything else is offline", async () => {
    await expect(replay(unauthorizedEx, () => getBoard())).rejects.toMatchObject({ kind: "signin" });
    await expect(replay(boardUnavailableEx, () => getBoard())).rejects.toMatchObject({ kind: "nodata" });
    await expect(replay(closesUnavailableEx, () => getCloses())).rejects.toMatchObject({ kind: "nodata" });
    await expect(replay(marketUnknownEx, () => getDetail("NOPE"))).rejects.toMatchObject({ kind: "offline" });
    await expect(replay(frontNoneEx, () => getFront("MES"))).rejects.toBeInstanceOf(FuturesError);
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("down"); }));
    await expect(getBoard()).rejects.toMatchObject({ kind: "offline" });
    vi.stubGlobal("fetch", vi.fn(async () => ({ status: 302, ok: false, type: "opaqueredirect", json: async () => ({}) })));
    await expect(getBoard()).rejects.toMatchObject({ kind: "signin" });
    vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, ok: true, type: "basic", json: async () => ({ nothing: 1 }) })));
    await expect(getBoard()).rejects.toMatchObject({ kind: "offline" });     // an answer without markets is not a board
  });
  it("a market name that is not a code is never sent", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    for (const bad of ["../x", "es", "ES/front", "", "A".repeat(13)]) {
      await expect(getDetail(bad)).rejects.toMatchObject({ kind: "offline" });
      await expect(getFront(bad)).rejects.toMatchObject({ kind: "offline" });
    }
    expect(f).not.toHaveBeenCalled();
  });
});

// ---- the real folder: every market and every live expiry is reachable --------------------------------------------------
const REAL = process.env.MICH_FUTURES_REAL ?? join(homedir(), "data/mich/futures");
const readBoard = () => { try { return JSON.parse(readFileSync(join(REAL, "prices/board.json"), "utf8")) as Board; } catch { return null; } };
const found = existsSync(join(REAL, "prices/board.json")) ? readBoard() : null;
const real = found && "decimals" in found.markets[0] ? found : null;   // a board written by a job older than this page (no decimals) is not read: the next nightly run rewrites it
describe.skipIf(!real)("the real data folder", () => {
  const rb = real as Board;
  const lay = real ? layout(rb) : (null as unknown as ReturnType<typeof layout>);      // describe bodies run even when skipped
  it("puts every market in exactly one place, and each code finds itself first in search", () => {
    const placed = [...lay.mains.map((m) => m.symbol), ...[...lay.kids.values()].flat().map((m) => m.symbol)];
    expect(rb.markets.length).toBeGreaterThan(100);
    expect([...placed].sort()).toEqual(rb.markets.map((m) => m.symbol).sort());
    expect(new Set(placed).size).toBe(placed.length);
    for (const m of rb.markets) expect(find(rb, lay, m.symbol)[0].symbol, m.symbol).toBe(m.symbol);
  });
  it("shows every live expiry of every market (the first 12 and a button for the rest)", () => {
    for (const m of rb.markets) {
      const d = JSON.parse(readFileSync(join(REAL, "prices", rb.version, `${m.symbol}.json`), "utf8")) as Detail;
      expect(d.expiries.length, m.symbol).toBe(m.expiries);
      expect(expiryRows(d.expiries, true).shown.map((e) => e.contract), m.symbol).toEqual(d.expiries.map((e) => e.contract));
      const first = expiryRows(d.expiries, false);
      expect(first.shown.length === d.expiries.length || first.toggle, m.symbol).toBe(true);
    }
  });
  it("every market on the board has a row of its own or sits in its main market's list, with a price in its own decimals", () => {
    for (const m of rb.markets) {
      const out = html(h(PriceRow, { m, asOf: rb.as_of, onOpen: noop }));
      expect(txt(out), m.symbol).toContain(m.name);
      expect(out, m.symbol).toContain(`class="px">${num(m.price, m.decimals)}<`);
    }
  });
});
