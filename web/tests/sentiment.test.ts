import { createElement as h } from "react";
import { renderToStaticMarkup as html } from "react-dom/server";
import { readFileSync, existsSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Market, Positioning, Sentiment, Trend } from "../lib/sentiment";
import { average, axisLabel, codeParts, decimals, find, funds, getSentiment, hitSub, layout, leanAt, leanLabel, move, niceStep, ordinal, points, price, quarterTicks, rowLabel, SentimentError, subParts, whyRows } from "../lib/sentiment";
import { MarketRow } from "../components/sentiment/MarketRow";
import { MarketGroup, type GroupContext } from "../components/sentiment/MarketGroup";
import { MarketOpen } from "../components/sentiment/MarketOpen";
import { Summary } from "../components/sentiment/Summary";
import { TrendMark } from "../components/sentiment/TrendMark";
import { OptionsBar } from "../components/OptionsBar";

const noop = () => {};
const txt = (markup: string) => markup.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();

const pos = (over: Partial<Positioning> = {}): Positioning => ({ side: "long", net_pct: 48.02, percentile: 77.2, change_pts: 14.38, report_date: "2026-12-21", participant: "Asset Manager", ...over });
const mk = (symbol: string, over: Partial<Market> = {}): Market => ({
  symbol, name: `Market ${symbol}`, group: "Stocks", subgroup: "US indexes", etf: null, main: null, headline: false, last_date: "2026-12-23",
  moves: { d1: 0.786, d5: 5.812, d21: -1.661 }, trend: "flat", positioning: null,
  chart: { dates: Array.from({ length: 60 }, (_, i) => `2026-${i < 30 ? "11" : "12"}-${String((i % 30) + 1).padStart(2, "0")}`), close: Array.from({ length: 60 }, (_, i) => 100 + i / 4) }, ...over,
});
const NINE = ["ES", "NQ", "YM", "RTY", "HG", "ZN", "US", "GC", "DX"];
function doc(extra: Market[] = [], over: Partial<Sentiment> = {}): Sentiment {
  const base = [
    mk("ES", { name: "S&P 500", etf: "SPY", headline: true, positioning: pos() }), mk("NQ", { name: "Nasdaq-100", etf: "QQQ", headline: true }), mk("YM", { headline: true }), mk("RTY", { headline: true, trend: "down" }),
    mk("ZN", { group: "Bonds", subgroup: "US Treasuries", headline: true }), mk("US", { group: "Bonds", subgroup: "US Treasuries", headline: true }),
    mk("HG", { group: "Commodities", subgroup: "Metals", name: "Copper", etf: "CPER", headline: true, trend: "down" }), mk("GC", { group: "Commodities", subgroup: "Metals", name: "Gold", etf: "GLD", headline: true, trend: "down" }),
    mk("DX", { group: "Others", subgroup: "Currencies", name: "US dollar", headline: true, trend: "up" }),
  ];
  const markets = [...base, ...extra];
  return {
    as_of: "2026-12-23", positioning_as_of: "2026-12-21", version: "v", groups: ["Stocks", "Bonds", "Commodities", "Others"],
    headline: base.map((m) => ({ symbol: m.symbol, group: m.group })),
    summary: { state: "safety", lean: -0.625, inputs: Object.fromEntries(NINE.map((s) => [s, markets.find((m) => m.symbol === s)!.trend])) },
    markets, ...over,
  };
}

describe("formats", () => {
  it("moves: one decimal, real minus, no sign on zero, a dash for nothing", () => {
    expect(move(0.786)).toBe("+0.8%");
    expect(move(-22.64)).toBe("\u221222.6%");
    expect(move(0)).toBe("0.0%");
    expect(move(0.04)).toBe("0.0%");
    expect(move(-0.04)).toBe("0.0%");
    expect(move(null)).toBe("\u2014");
  });
  it("funds: whole percent on a row, one decimal under 1% and in the facts; the change in points", () => {
    expect(funds(pos())).toBe("long 48%");
    expect(funds(pos({ side: "short", net_pct: -3.4 }))).toBe("short 3%");
    expect(funds(pos({ net_pct: 0.54 }))).toBe("long 0.5%");
    expect(funds(pos(), true)).toBe("long 48.0%");
    expect(points(14.38)).toBe("+14.4 pts");
    expect(points(-47.33)).toBe("\u221247.3 pts");
    expect(points(0.01)).toBe("0.0 pts");
  });
  it("ordinals are clamped to 1..99", () => {
    expect([0.3, 1, 2, 3, 4, 11, 12, 13, 21, 22, 63, 77.2, 99.9, 100].map(ordinal)).toEqual(["1st", "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "63rd", "77th", "99th", "99th"]);
  });
  it("a lean that rounds to zero never reads as minus zero", () => {
    expect(leanLabel(-0.001)).toBe("Lean 0.00, on a scale from \u22122 (safety) to +2 (risk)");
    expect(leanLabel(-0.625)).toContain("Lean \u22120.63");
  });
  it("the lean marker sits between -2 and +2", () => {
    expect([-2, -0.625, 0, 2, 3, -9].map(leanAt)).toEqual([0, 34.375, 50, 100, 100, 0]);
  });
  it("prices use the market's own decimals", () => {
    expect(decimals([7441.5, 7299.53])).toBe(2);
    expect(decimals([19.005, 19.0])).toBe(3);
    expect(decimals([100, 101])).toBe(0);
    expect(decimals([0.0000123456789])).toBe(7);
    expect(price(7441.5, 2)).toBe("7,441.50");
    expect(price(-3.5, 1)).toBe("\u22123.5");
  });
  it("axis steps are round and labels short", () => {
    expect(niceStep(6400, 7900)).toBe(500);
    expect(niceStep(6500, 7500)).toBe(200);
    expect(axisLabel(7500, 500)).toBe("7,500");
    expect(axisLabel(12500, 1000)).toBe("12.5k");
    expect(axisLabel(0.25, 0.05)).toBe("0.25");
    // neighbouring lines of a narrow range at a high price must read differently (the reviewer's JB case: 131, 131.5, 132, 132.5)
    const step = niceStep(130.8, 132.7);
    expect(step).toBe(0.5);
    expect([131, 131.5, 132, 132.5].map((v) => axisLabel(v, step))).toEqual(["131.0", "131.5", "132.0", "132.5"]);
    expect([0.1, 0.2, 0.5, 1, 2, 5, 10, 100].map((st) => axisLabel(3 * st, st))).toEqual(["0.3", "0.6", "1.5", "3", "6", "15", "30", "300"]);
  });
  it("moving averages start when the window is full; the x labels are the first sessions of Jan, Apr, Jul and Oct", () => {
    expect(average([1, 2, 3, 4], 2)).toEqual([null, 1.5, 2.5, 3.5]);
    expect(average([1, 2], 5)).toEqual([null, null]);
    expect(quarterTicks(["2026-01-02", "2026-01-05", "2026-02-02", "2026-04-01", "2026-04-02", "2026-07-01", "2026-10-01", "2026-11-02"])).toEqual([[3, "Apr"], [5, "Jul"], [6, "Oct"]]);
    expect(quarterTicks(["2026-04-01", "2026-04-02"])).toEqual([]);
  });
});

describe("a market's lines", () => {
  it("phone line two is ETF and code; a code with no name shows only itself; an ended market says when", () => {
    expect(subParts(mk("ES", { name: "S&P 500", etf: "SPY" }), "2026-12-23")).toEqual(["SPY", "ES"]);
    expect(subParts(mk("ZW", { name: "ZW" }), "2026-12-23")).toEqual([]);
    expect(subParts(mk("JB", { name: "JB", last_date: "2026-02-06" }), "2026-12-23")).toEqual(["last 6 Feb"]);
    expect(subParts(mk("OLD", { name: "Old", last_date: "2025-12-30" }), "2026-12-23")).toEqual(["OLD", "last 30 Dec 2025"]);
    expect(codeParts(mk("ES", { name: "S&P 500" }), "2026-12-23")).toEqual(["ES"]);
    expect(codeParts(mk("ZW", { name: "ZW" }), "2026-12-23")).toEqual([]);
  });
  it("the spoken label has the trend, the moves and the funds", () => {
    expect(rowLabel(mk("ES", { name: "S&P 500", positioning: pos() }))).toBe("S&P 500, trend flat, day +0.8%, week +5.8%, month \u22121.7%, funds long 48%, 77th percentile of 3 years");
    expect(rowLabel(mk("PRK", { trend: null }))).toBe("Market PRK, no trend, day +0.8%, week +5.8%, month \u22121.7%");
  });
});

describe("where every market sits", () => {
  const extra = [
    mk("MES", { main: "ES", name: "Micro S&P 500" }), mk("MNQ", { main: "NQ", name: "Micro Nasdaq-100" }), mk("ORPHAN", { main: "GONE", name: "Orphan" }),
    mk("A", { main: "B" }), mk("B", { main: "A" }),                                       // a loop: both keep their own row
    mk("CHILD", { main: "MES", name: "Child of a micro" }),                                // a chain: sits under the root
    mk("SX5E", { subgroup: "World indexes", name: "Euro Stoxx 50" }), mk("AEX", { subgroup: "World indexes", name: "AEX" }),
    mk("ZZ", { group: "Metals-and-more", subgroup: "Odd things", name: "New thing" }),   // a group the data adds later
    mk("NEWSUB", { subgroup: "Brand new subgroup", name: "Zeta" }),
    mk("UNK", { group: "Others", subgroup: "Unidentified", name: "UNK" }),
    mk("VSTOXX", { group: "Others", subgroup: "Volatility" }),
  ];
  const d = doc(extra, { headline: [...doc().headline, { symbol: "ES", group: "Stocks" }].slice(0, 9), groups: ["Stocks", "Bonds", "Commodities", "Others"] });
  const lay = layout(d);
  const rowsOf = (g: string) => lay.groups.find((x) => x.name === g)!;

  it("headline markets are rows in headline order; the rest are 'more' by subgroup, A-Z; a smaller listing is only under its main", () => {
    const st = rowsOf("Stocks");
    expect(st.head.map((m) => m.symbol)).toEqual(["ES", "NQ", "YM", "RTY"]);
    expect(st.subs.map((s) => s.name)).toEqual(["US indexes", "World indexes", "Brand new subgroup"]);   // known ones first, a new one after
    expect(st.subs[1].rows.map((m) => m.name)).toEqual(["AEX", "Euro Stoxx 50"]);
    const inMore = st.subs.flatMap((s) => s.rows.map((m) => m.symbol));
    expect(inMore).not.toContain("MES");
    expect(inMore).toContain("ORPHAN");           // its main is not in the data: its own row
    expect(inMore).toEqual(expect.arrayContaining(["A", "B"]));
    expect(lay.kids.get("ES")!.map((m) => m.symbol)).toEqual(["MES", "CHILD"]);
    expect(lay.home("CHILD")).toBe("ES");
    expect(lay.home("MES")).toBe("ES");
    expect(lay.home("A")).toBe("A");
    expect(st.more).toBe(inMore.length);
  });
  it("the last subgroup of Others is 'Unidentified', shown as Other; a group the data adds follows the known ones", () => {
    const ot = rowsOf("Others");
    expect(ot.subs.map((s) => s.label)).toEqual(["Volatility", "Other"]);   // the dollar is a headline row, so Currencies has nothing in "more"
    expect(lay.groups.map((g) => g.name)).toEqual(["Stocks", "Bonds", "Commodities", "Others", "Metals-and-more"]);
    expect(rowsOf("Metals-and-more").noun).toBe("markets");
  });
  it("the tally counts main listings (headline and more), not the smaller ones, and not a missing trend", () => {
    const st = rowsOf("Stocks").tally;
    const rows = [...rowsOf("Stocks").head, ...rowsOf("Stocks").subs.flatMap((s) => s.rows)];
    expect(st.up + st.flat + st.down).toBe(rows.filter((m) => m.trend).length);
    expect(st.down).toBe(1);
  });
  it("EVERY symbol in the data is reachable: a row, or under its main's 'Also listed'; and its exact code finds it first", () => {
    const rows = new Set(lay.groups.flatMap((g) => [...g.head, ...g.subs.flatMap((s) => s.rows)].map((m) => m.symbol)));
    const listed = new Set([...lay.kids.values()].flat().map((m) => m.symbol));
    for (const m of d.markets) {
      expect(rows.has(m.symbol) !== listed.has(m.symbol), `${m.symbol} is in exactly one place`).toBe(true);
      expect(find(d, lay, m.symbol)[0]?.symbol, `search ${m.symbol}`).toBe(m.symbol);
      expect(find(d, lay, m.symbol.toLowerCase())[0]?.symbol, `search ${m.symbol} lower case`).toBe(m.symbol);
    }
    expect(rows.size + listed.size).toBe(d.markets.length);
  });
  it("a market flagged headline but missing from the headline list is still a row", () => {
    const x = doc([mk("SPARE", { headline: true })]);
    const l = layout(x);
    expect(l.groups[0].subs.flatMap((s) => s.rows.map((m) => m.symbol))).toContain("SPARE");
  });
});

describe("odd data does not lose or double a market", () => {
  it("a headline symbol listed twice gets one row and is counted once", () => {
    const d = doc();
    d.headline = [...d.headline, d.headline[0]];
    const l = layout(d);
    expect(l.groups[0].head.map((m) => m.symbol)).toEqual(["ES", "NQ", "YM", "RTY"]);
    expect(l.groups[0].tally.flat + l.groups[0].tally.up + l.groups[0].tally.down).toBe(4);
  });
  it("a group or subgroup named like an Object property is an ordinary name", () => {
    const d = doc([mk("P1", { group: "constructor", subgroup: "toString", name: "Proto" }), mk("P2", { subgroup: "constructor", name: "Proto 2" })]);
    const l = layout(d);
    const g = l.groups.find((x) => x.name === "constructor")!;
    expect(g.noun).toBe("markets");
    expect(g.subs.map((s) => s.label)).toEqual(["toString"]);
    expect(l.groups[0].subs.map((s) => s.label)).toContain("constructor");
  });
  it("a market pointing at itself, or at a headline market, keeps a row", () => {
    const d = doc([mk("SELF", { main: "SELF", name: "Self" })]);
    d.markets.find((m) => m.symbol === "NQ")!.main = "ES";    // a headline market with a main stays a headline row
    const l = layout(d);
    const rows = new Set(l.groups.flatMap((g) => [...g.head, ...g.subs.flatMap((s) => s.rows)].map((m) => m.symbol)));
    expect(rows.has("SELF")).toBe(true);
    expect(rows.has("NQ")).toBe(true);
    expect(l.kids.get("ES")).toBeUndefined();
  });
});

describe("search", () => {
  it("a query with no letters or digits finds nothing by name", () => {
    const d = doc([mk("X1", { name: "Euro (mini)" }), mk("X2", { name: "Wheat - spring" })]);
    const l = layout(d);
    expect(find(d, l, "(")).toEqual([]);
    expect(find(d, l, "-")).toEqual([]);
    expect(find(d, l, "mini")[0].symbol).toBe("X1");
  });
  const d = doc([mk("MES", { main: "ES", name: "Micro S&P 500", etf: "SPY" }), mk("GCZ", { name: "Gold something", group: "Commodities", subgroup: "Metals" }), mk("TGOLD", { name: "Tin and gold", group: "Commodities", subgroup: "Metals" }), mk("XYZ", { name: "XYZ", subgroup: "Unidentified", group: "Others" })]);
  const lay = layout(d);
  const syms = (q: string) => find(d, lay, q).map((m) => m.symbol);
  it("exact code, then exact ETF, then prefixes, then words, then containing; ties: main listings first", () => {
    expect(syms("gold")).toEqual(["GC", "GCZ", "TGOLD"].slice(0, 1).concat(["GCZ", "TGOLD"]).filter((x, i, a) => a.indexOf(x) === i));
    expect(syms("SPY")).toEqual(["ES", "MES"]);                 // the ETF of both: the main listing first
    expect(syms("es")[0]).toBe("ES");
    expect(syms("  ")).toEqual([]);
    expect(syms("zzzz")).toEqual([]);
  });
  it("a search row says ETF and subgroup, 'with <main>' for a smaller listing, and nothing for an unidentified code", () => {
    expect(hitSub(d.markets.find((m) => m.symbol === "ES")!, lay)).toEqual(["SPY", "US indexes"]);
    expect(hitSub(d.markets.find((m) => m.symbol === "MES")!, lay)).toEqual(["with S&P 500"]);
    expect(hitSub(d.markets.find((m) => m.symbol === "XYZ")!, lay)).toEqual([]);
    expect(hitSub(mk("C", { group: "Commodities", subgroup: "Other" }), lay)).toEqual(["Commodities"]);
  });
});

describe("the summary", () => {
  it("lists the nine inputs, movers first, in the list order otherwise; a missing one stays in place after the movers", () => {
    const d = doc();
    const rows = whyRows(d);
    expect(rows.map((r) => r.label)).toEqual(["Risk", "Safety"]);
    expect(rows[0].items.map((i) => i.symbol)).toEqual(["RTY", "HG", "ES", "NQ", "YM"]);
    expect(rows[1].items.map((i) => i.symbol)).toEqual(["GC", "DX", "ZN", "US"]);
    expect(rows[1].items.map((i) => i.name)).toEqual(["Gold", "Dollar", "10-year", "30-year"]);
    d.summary.inputs.ES = null;
    expect(whyRows(d)[0].items.map((i) => i.symbol)).toEqual(["RTY", "HG", "ES", "NQ", "YM"]);
  });
  it("says the page's own words and draws the lean marker", () => {
    const m = txt(html(h(Summary, { doc: doc(), onGo: noop, onFind: noop })));
    expect(m).toContain("Prices 23 Dec 2026 \u00b7 Funds 21 Dec");
    expect(m).toContain("Market futures");
    expect(m).not.toMatch(/Leaning|Mixed|No reading/);
    expect(m).toContain("Name, code or ETF");
    const raw = html(h(Summary, { doc: doc(), onGo: noop, onFind: noop }));
    expect(raw).toContain('style="left:34.375%"');
    expect(raw).toContain('aria-label="Lean \u22120.63, on a scale from \u22122 (safety) to +2 (risk)"');
    expect(raw).toContain('<span class="on">safety</span>');
    expect(raw).toContain('href="#ES"');
  });
  it("the heading is the same for every reading; no reading has no lean row; a mixed one keeps both end words quiet; the date line drops funds when there are none", () => {
    const u = html(h(Summary, { doc: doc([], { summary: { state: "unavailable", lean: null, inputs: { ES: null } }, positioning_as_of: null }), onGo: noop, onFind: noop }));
    expect(txt(u)).toContain("Market futures");
    expect(txt(u)).not.toMatch(/Leaning|Mixed|No reading/);
    expect(u).not.toContain('class="lean"');
    expect(txt(u)).toContain("Prices 23 Dec 2026");
    expect(txt(u)).not.toContain("Funds");
    const mixed = html(h(Summary, { doc: doc([], { summary: { state: "mixed", lean: -0.25, inputs: {} } }), onGo: noop, onFind: noop }));
    expect(txt(mixed)).toContain("Market futures");
    expect(mixed).not.toMatch(/Leaning|Mixed|No reading/);
    expect(mixed).not.toContain('class="on"');
  });
});

describe("rows and open markets", () => {
  const row = (m: Market, over: Record<string, unknown> = {}) => html(h(MarketRow, { m, asOf: "2026-12-23", fundsAsOf: "2026-12-21", onToggle: noop, ...over }));
  it("a row: trend mark with its word, name, code, ETF, three moves, funds and the 3-year strip", () => {
    const r = row(mk("ES", { name: "S&P 500", etf: "SPY", positioning: pos() }));
    expect(r).toContain('aria-expanded="false"');
    expect(r).toContain('class="tr flat"');
    for (const t of ["S&amp;P 500", ">ES<", ">SPY<", "+0.8%", "+5.8%", "\u22121.7%", "long 48%", "77th"]) expect(r).toContain(t);
    expect(r).toContain('style="left:77.2%"');
  });
  it("the strip is clamped to 1..99, shows the report date when it is older, and nothing when there are too few reports", () => {
    expect(row(mk("A", { positioning: pos({ percentile: 0.3 }) }))).toContain('style="left:1%"');
    expect(row(mk("A", { positioning: pos({ percentile: 100 }) }))).toContain('style="left:99%"');
    const stale = row(mk("ZO", { positioning: pos({ percentile: null, report_date: "2026-11-10" }) }));
    expect(stale).toContain('<span class="when">10 Nov</span>');
    expect(stale).not.toContain('class="rank"');
    const few = row(mk("RY", { positioning: pos({ percentile: null }) }));
    expect(few).not.toContain('class="when"');
    expect(few).not.toContain('class="rank"');
    expect(few).toContain("long 48%");
  });
  it("no positioning leaves the funds space empty; no ETF leaves its slot empty; no trend is a dash; a missing move is a muted dash", () => {
    const r = row(mk("PRK", { trend: null, moves: { d1: null, d5: null, d21: null } }));
    expect(r).toContain('<span class="fu"></span>');
    expect(r).toContain('class="tr none"');
    expect(r).toContain('<span class="etf"></span>');
    expect(r.match(/class="n d\d+ none"/g)).toHaveLength(3);
    expect(r).not.toContain("no data");
  });
  it("volatility swaps the colours (a class), the arrow still follows the trend", () => {
    const r = row(mk("VX", { subgroup: "Volatility", trend: "up" }));
    expect(r).toContain('class="tr up inv"');
    expect(html(h(TrendMark, { trend: "down" }))).toContain('class="tr down"');
  });
  it("an open market: the facts, with the percentile strip, the change and the older report; and its smaller listings", () => {
    const m = mk("ES", { name: "S&P 500", positioning: pos({ report_date: "2026-12-16" }) });
    const kid = mk("MES", { name: "Micro S&P 500", main: "ES", positioning: pos({ net_pct: 16 }) });
    const o = html(h(MarketOpen, { m, kids: [kid], asOf: "2026-12-23", fundsAsOf: "2026-12-21", hit: "MES" }));
    const t = txt(o);
    expect(t).toContain("Trend flat");
    expect(t).toContain("Asset managers long 48.0%");
    expect(t).toContain("Against 3 years 77th percentile");
    expect(t).toContain("Since last report +14.4 pts");
    expect(t).toContain("Report 16 Dec");
    expect(t).toContain("Also listed");
    expect(o).toContain('class="mkt hit"');
    expect(o).toContain('id="open-ES"');
    const plain = txt(html(h(MarketOpen, { m: mk("PRK", { trend: null }), kids: [], asOf: "2026-12-23", fundsAsOf: "2026-12-21", hit: null })));
    expect(plain).not.toContain("Also listed");
    expect(plain).not.toContain("Against");
  });
  it("participants are named as in the spec", () => {
    const t = (participant: string) => txt(html(h(MarketOpen, { m: mk("X", { positioning: pos({ participant }) }), kids: [], asOf: "2026-12-23", fundsAsOf: "2026-12-21", hit: null })));
    expect(t("Managed Money")).toContain("Managed money long");
    expect(t("Leveraged Funds")).toContain("Leveraged funds long");
  });
});

describe("a group", () => {
  const d = doc([mk("SX5E", { subgroup: "World indexes", name: "Euro Stoxx 50" }), mk("MES", { main: "ES", name: "Micro S&P 500" })]);
  const lay = layout(d);
  const ctx = (over: Partial<GroupContext> = {}): GroupContext => ({ asOf: d.as_of, fundsAsOf: d.positioning_as_of, lay, openSym: null, hit: null, moreOpen: new Set(), onMore: noop, onRow: noop, ...over });
  const g = (name: string, over: Partial<GroupContext> = {}) => html(h(MarketGroup, { g: lay.groups.find((x) => x.name === name)!, ctx: ctx(over) }));
  it("head, tally, column heads and 'N more'; the rows of a closed 'more' are not rendered", () => {
    const r = g("Stocks");
    expect(txt(r)).toContain("Stocks 0 up \u00b7 4 flat \u00b7 1 down");
    expect(txt(r)).toContain("Trend ETF Day Week Month Funds 3 years");
    expect(txt(r)).toContain("1 more stocks");
    expect(r).not.toContain("Euro Stoxx 50");
    expect(r).not.toContain("<details open");
  });
  it("an open 'more' lists its subgroups; an open market sits right under its row", () => {
    const r = g("Stocks", { moreOpen: new Set(["Stocks"]), openSym: "ES" });
    expect(r).toContain("Euro Stoxx 50");
    expect(txt(r)).toContain("World indexes");
    expect(r.indexOf('id="m-ES"')).toBeLessThan(r.indexOf('id="open-ES"'));
    expect(r.indexOf('id="open-ES"')).toBeLessThan(r.indexOf('id="m-NQ"'));
    expect(r).toContain('id="m-ES" aria-expanded="true"');
  });
  it("a group with nothing beyond its headline rows has no 'more'", () => {
    expect(g("Bonds")).not.toContain("more bonds");
  });
});

describe("the tabs", () => {
  it("the options bar has the fourth tab, and marks it current", () => {
    const m = html(h(OptionsBar, { current: "sentiment", theme: "light", flipTheme: noop }));
    expect(m).toContain('<a href="/options/sentiment" aria-current="page">sentiment</a>');
    expect(m).toContain('<a href="/options/compose">compose</a>');
    expect(m.match(/aria-current/g)).toHaveLength(1);
  });
});

describe("no warnings, flags or caveats anywhere on the page", () => {
  it("none of the words the job's flags or a caveat would use reach the markup", () => {
    const d = doc([mk("MES", { main: "ES" }), mk("JB", { last_date: "2026-02-06", name: "JB" }), mk("ZO", { positioning: pos({ report_date: "2026-11-10", percentile: null }) })]);
    const lay = layout(d);
    const ctx: GroupContext = { asOf: d.as_of, fundsAsOf: d.positioning_as_of, lay, openSym: "ES", hit: null, moreOpen: new Set(["Stocks", "Bonds", "Commodities", "Others"]), onMore: noop, onRow: noop };
    const page = html(h("div", null, h(Summary, { doc: d, onGo: noop, onFind: noop }), ...lay.groups.map((g) => h(MarketGroup, { key: g.name, g, ctx }))));
    for (const w of ["warning", "caution", "caveat", "stale", "disclaimer", "unverified", "unreliable", "may be", "not advice", "estimate", "approximate"]) expect(page.toLowerCase(), w).not.toContain(w);
  });
});

describe("the client", () => {
  afterEach(() => vi.unstubAllGlobals());
  const reply = (status: number, body: unknown, type = "basic") => { const r = new Response(JSON.stringify(body), { status }); Object.defineProperty(r, "type", { value: type }); return r; };
  it("returns the document", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, doc())));
    expect((await getSentiment()).as_of).toBe("2026-12-23");
  });
  it("tells signed out (401 or an Access redirect), no data (the API's own 503) and offline apart", async () => {
    const kind = async (r: Response | Error) => { vi.stubGlobal("fetch", vi.fn(async () => { if (r instanceof Error) throw r; return r; })); try { await getSentiment(); return "ok"; } catch (e) { return (e as SentimentError).kind; } };
    expect(await kind(reply(401, {}))).toBe("signin");
    expect(await kind(reply(200, {}, "opaqueredirect"))).toBe("signin");
    expect(await kind(reply(503, { error: { code: "sentiment_unavailable" } }))).toBe("nodata");
    expect(await kind(reply(503, { error: { code: "auth_unavailable" } }))).toBe("offline");
    expect(await kind(reply(502, { error: { code: "upstream_unavailable" } }))).toBe("offline");
    expect(await kind(reply(200, { nothing: true }))).toBe("offline");
    expect(await kind(new Error("down"))).toBe("offline");
  });
});

// The real file, when this machine has it: every symbol the vendor sent is reachable on the page. (Not in git: the data is private.)
const REAL = process.env.MICH_FUTURES_REAL ?? join(homedir(), "data/mich/futures/sentiment.json");
describe.skipIf(!existsSync(REAL))("the real sentiment.json", () => {
  const raw = JSON.parse(existsSync(REAL) ? readFileSync(REAL, "utf8") : "{}") as Sentiment;
  const lay = existsSync(REAL) ? layout(raw) : (null as never);   // the body of a skipped suite still runs: without the file there is nothing to lay out
  it("every symbol is a row or under its main's 'Also listed', exactly once", () => {
    const rows = lay.groups.flatMap((g) => [...g.head, ...g.subs.flatMap((s) => s.rows)].map((m) => m.symbol));
    const listed = [...lay.kids.values()].flat().map((m) => m.symbol);
    expect([...rows, ...listed].sort()).toEqual(raw.markets.map((m) => m.symbol).sort());
    expect(new Set([...rows, ...listed]).size).toBe(raw.markets.length);
  });
  it("searching any code puts that market first, and every one has a home that is a row", () => {
    const rows = new Set(lay.groups.flatMap((g) => [...g.head, ...g.subs.flatMap((s) => s.rows)].map((m) => m.symbol)));
    for (const m of raw.markets) {
      expect(find(raw, lay, m.symbol)[0]?.symbol, m.symbol).toBe(m.symbol);
      expect(rows.has(lay.home(m.symbol)), `${m.symbol} home`).toBe(true);
    }
  });
  it("the 15 headline markets are the first rows of their groups, and the nine inputs exist", () => {
    expect(lay.groups.reduce((n, g) => n + g.head.length, 0)).toBe(raw.headline.length);
    for (const s of NINE) expect(lay.by.has(s), s).toBe(true);
  });
  it("every row renders, open or not (nothing throws on the real data)", () => {
    const ctx: GroupContext = { asOf: raw.as_of, fundsAsOf: raw.positioning_as_of, lay, openSym: null, hit: null, moreOpen: new Set(raw.groups), onMore: noop, onRow: noop };
    const out = lay.groups.map((g) => html(h(MarketGroup, { g, ctx }))).join("");
    expect((out.match(/class="mkt"/g) ?? []).length).toBe(raw.markets.length - [...lay.kids.values()].flat().length);
    for (const m of raw.markets) { if (m.chart.close.length) html(h(MarketOpen, { m, kids: lay.kids.get(m.symbol) ?? [], asOf: raw.as_of, fundsAsOf: raw.positioning_as_of, hit: null })); }
  });
  it("the trend of a volatility market keeps its true direction and swaps its colours", () => {
    for (const m of raw.markets.filter((x) => x.subgroup === "Volatility" && x.trend)) {
      expect(html(h(TrendMark, { trend: m.trend as Trend, inv: true }))).toContain(`tr ${m.trend} inv`);
    }
  });
});
