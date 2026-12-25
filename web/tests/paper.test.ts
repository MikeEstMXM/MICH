import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OptionsError } from "../lib/options";
import type { OptionsParam } from "../lib/options";
import type { PaperBook, PaperState } from "../lib/paper";
import { amountText, anchors, bounds, cleanAmount, daysTo, etDay, etWhen, figures, getPaperState, legName, liveBooks, navSeries, parseOcc, positionRows,
  reinitPaper, settingsFacts, startPaper, startView, stopPaper, tradeRows } from "../lib/paper";
import { PaperAccountList } from "../components/PaperAccountList";
import { PaperStatus } from "../components/PaperStatus";
import { PaperStrategy } from "../components/PaperStrategy";
import { StartBlock } from "../components/StartBlock";
import { OptionsBar } from "../components/OptionsBar";

const book = (over: Partial<PaperBook> = {}): PaperBook => ({
  id: 1, code: "SPY_30D_95_110_COLLAR", label: "Collar 95/110", status: "running", started: "2026-12-14T15:20:00Z",
  stopped: null, allocated: 75000, cash: 3200, value: 75420, settings: { target_dte: 30 }, start_spot: 700, next_run: null, stopping_at: null,
  positions: [
    { symbol: "SPY270115C00780000", kind: "option", right: "call", strike: 780, expiry: "2027-01-15", qty: -1, avg_price: 5.5, mark: 5.1, value: -510 },
    { symbol: "SPY", kind: "stock", right: null, strike: null, expiry: null, qty: 103, avg_price: 703.4, mark: 707.1, value: 72831.3 },
    { symbol: "SPY270115P00650000", kind: "option", right: "put", strike: 650, expiry: "2027-01-15", qty: 1, avg_price: 5.7, mark: 5.9, value: 590 },
  ],
  nav: [{ date: "2026-12-14", nav: 75000, spy: 700, kind: "start" }, { date: "2026-12-14", nav: 75010, spy: 703, kind: "eod" }, { date: "2026-12-15", nav: 75420, spy: 707, kind: "eod" }],
  fills: [
    { ts: "2026-12-14T15:31:00Z", symbol: "SPY", qty: 100, price: 703.4, cash: -70340, source: "run" },
    { ts: "2026-12-14T15:31:05Z", symbol: "SPY", qty: 3, price: 703.6, cash: -2110.8, source: "run" },
    { ts: "2026-12-14T15:32:00Z", symbol: "SPY270115C00780000", qty: -1, price: 5.5, cash: 550, source: "run" },
  ],
  note: null, ...over,
});
const state = (over: Partial<PaperState> = {}): PaperState => ({
  schema: 1, generated_at: "2026-12-15T15:00:00Z", trader: { alive: true, age_s: 5 },
  status: { state: "ok", out_of_sync: false, needs_reinit: false }, unallocated: 25000.6,
  minimums: { as_of: null, spot: 700, strategies: { SPY_30D_95_110_COLLAR: { amount: 73920.4 }, CONDITIONAL_BXMC: { amount: 147834 }, TREND_PUT_SPREAD: { amount: null, reason: "x" }, BIG: { amount: 20000 } } },
  books: [], schedule: { next_run: null }, ...over,
});
const free = (over: Partial<PaperState> = {}) => state({ unallocated: 100000, ...over });

describe("Start view", () => {
  it("opens with the minimum rounded up to $100 and the free cash rounded down", () => {
    expect(startView(free(), "SPY_30D_95_110_COLLAR")).toEqual({ kind: "open", min: 74000, free: 100000 });
    expect(startView(state({ unallocated: 25000.99 }), "BIG")).toEqual({ kind: "open", min: 20000, free: 25000 });
  });
  it("rounds to the next dollar when the $100 step would not fit the free cash", () => {
    expect(bounds(73920.4, 73950)).toEqual({ min: 73921, free: 73950 });
    expect(bounds(73920.4, 100000)).toEqual({ min: 74000, free: 100000 });
  });
  it("is hidden while the paper API is down, and 'not available' for a strategy without a minimum (TREND_PUT_SPREAD)", () => {
    expect(startView(null, "X")).toEqual({ kind: "hidden" });
    expect(startView(free(), "TREND_PUT_SPREAD")).toEqual({ kind: "paused", why: "unavailable" });
    expect(startView(free(), "NOT_LISTED")).toEqual({ kind: "paused", why: "unavailable" });
  });
  it("pauses for no room, out of sync, a reset account and a silent trader, in that strength", () => {
    expect(startView(state({ unallocated: 100000 }), "CONDITIONAL_BXMC")).toEqual({ kind: "paused", why: "room", min: 147834, free: 100000 });
    expect(startView(free({ status: { state: "out_of_sync", out_of_sync: true, needs_reinit: false } }), "BIG")).toEqual({ kind: "paused", why: "sync" });
    expect(startView(free({ status: { state: "needs_reinit", out_of_sync: false, needs_reinit: true } }), "BIG")).toEqual({ kind: "paused", why: "reinit" });
    expect(startView(free({ trader: { alive: false, age_s: 9999 } }), "BIG")).toEqual({ kind: "paused", why: "trader" });
  });
  it("shows the running book instead of Start", () => {
    const s = free({ books: [book()] });
    const v = startView(s, "SPY_30D_95_110_COLLAR");
    expect(v.kind).toBe("running");
    expect(startView(free({ books: [book({ status: "stopped" })] }), "SPY_30D_95_110_COLLAR").kind).toBe("open");
  });
  it("amount input: digits only, thousands separators, whole dollars", () => {
    expect(cleanAmount("$1,234.56abc")).toBe("1234");
    expect(cleanAmount("007")).toBe("7");
    expect(cleanAmount("99999999999999")).toHaveLength(10);
    expect(amountText("1234567")).toBe("1,234,567");
    expect(amountText("")).toBe("");
  });
});

const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);
const startEl = (s: PaperState | null) => createElement(StartBlock, { code: "SPY_30D_95_110_COLLAR", label: "Collar 95/110", state: s, onStarted: () => {}, onRefresh: () => {}, onSignedOut: () => {} });

describe("Start block markup", () => {
  it("idle: one quiet secondary button", () => {
    const h = html(startEl(free()));
    expect(h).toContain('class="start-sec"');
    expect(h).toContain("btn btn-secondary btn-block start-open");
    expect(h).toContain("Start paper trading");
    expect(h).not.toContain("disabled");
  });
  it("nothing at all while the paper API is down", () => { expect(html(startEl(null))).toBe(""); });
  it("paused states: the button is disabled and one plain line says why", () => {
    expect(html(startEl(state({ unallocated: 100000, minimums: { as_of: null, spot: 1, strategies: { SPY_30D_95_110_COLLAR: { amount: 212300 } } } })))).toMatch(/disabled=""[^>]*>Start paper trading<\/button><p class="start-why">Needs \$212,300 .*\$100,000 free/);
    expect(html(startEl(free({ status: { state: "out_of_sync", out_of_sync: true, needs_reinit: false } })))).toContain("Out of sync with Alpaca");
    const reinit = html(startEl(free({ status: { state: "needs_reinit", out_of_sync: false, needs_reinit: true } })));
    expect(reinit).toContain('<a class="start-why link" href="/options/paper"');
    expect(reinit).toContain("Paper account reset");
    const na = html(createElement(StartBlock, { code: "TREND_PUT_SPREAD", label: "Trend put spread", state: free(), onStarted: () => {}, onRefresh: () => {}, onSignedOut: () => {} }));
    expect(na).toContain("Not available");
    expect(na).toContain("disabled");
  });
  it("running: a link to the paper page, in place of the button", () => {
    const h = html(startEl(free({ books: [book()] })));
    expect(h).toContain('href="/options/paper#SPY_30D_95_110_COLLAR"');
    expect(h).toContain("Running since 14 Dec 2026");
    expect(h).toContain("$75,420");
    expect(h).not.toContain("<button");
  });
  it("carries no warning or editorial text anywhere", () => {
    for (const s of [free(), null, free({ books: [book()] })]) expect(html(startEl(s))).not.toMatch(/risk|warning|disclaimer|advice|losses|guarantee/i);
  });
});

describe("paper figures", () => {
  it("one point per day: the close wins over the start row; SPY is scaled to the allocation from the start price", () => {
    const b = book();
    expect(navSeries(b).map((p) => [p.date, p.nav])).toEqual([["2026-12-14", 75010], ["2026-12-15", 75420]]);
    const f = figures(b);
    expect(f.value).toBe(75420);
    expect(f.ret).toBeCloseTo(75420 / 75000 - 1, 6);
    expect(f.spy).toBeCloseTo(707 / 700 - 1, 6);
    expect(f.series?.spy[1]).toBeCloseTo(75000 * 707 / 700, 4);
    expect(f.lastDate).toBe("2026-12-15");
  });
  it("a new book has a value and no return, no chart", () => {
    const f = figures(book({ status: "new", value: 75000, nav: [{ date: "2026-12-14", nav: 75000, spy: 700, kind: "start" }] }));
    expect(f.ret).toBeNull(); expect(f.spy).toBeNull(); expect(f.series).toBeNull();
  });
  it("a running book with one mark has a return but no chart", () => {
    const f = figures(book({ nav: [{ date: "2026-12-14", nav: 75010, spy: 703, kind: "eod" }] }));
    expect(f.series).toBeNull(); expect(f.ret).not.toBeNull();
  });
  it("lists running books oldest first, with unique anchors", () => {
    const s = state({ books: [book({ id: 3, started: "2026-12-15T15:00:00Z" }), book({ id: 2, status: "stopped" }), book({ id: 1 }), book({ id: 4, code: "OTHER", started: "2026-12-16T15:00:00Z" })] });
    const live = liveBooks(s);
    expect(live.map((b) => b.id)).toEqual([1, 3, 4]);
    expect([...anchors(live).values()]).toEqual(["SPY_30D_95_110_COLLAR", "SPY_30D_95_110_COLLAR-3", "OTHER"]);
  });
  it("New York dates and times", () => {
    expect(etDay("2026-12-14T03:00:00Z")).toBe("2026-12-13");
    expect(etDay("2026-12-14")).toBe("2026-12-14");
    expect(etWhen("2026-12-15T15:00:00Z", "2026-12-15")).toBe("10:00 ET");
    expect(etWhen("2026-12-15T15:00:00Z", "2026-12-14")).toBe("15 Dec, 10:00 ET");
    expect(etWhen("2026-07-15T14:00:00Z", "")).toBe("15 Jul, 10:00 ET"); // summer time
  });
});

describe("positions and trades", () => {
  it("shares, then legs by expiry (puts first), then cash; real minus; days to expiry", () => {
    const rows = positionRows(book(), "2026-12-14");
    expect(rows.map((r) => r.name)).toEqual(["SPY", "Put 650", "Call 780", "Cash"]);
    expect(rows[0].sub).toBe("$707.10");
    expect(rows[1].sub).toBe("15 Jan 2027 \u00b7 32 days");
    expect(rows[3]).toMatchObject({ cash: true, value: 3200 });
    expect(daysTo("2027-01-15", "2026-12-14")).toBe(32);
  });
  it("the partial fills of one order are one trade row; options show leg and price; newest first", () => {
    const rows = tradeRows(book());
    expect(rows).toHaveLength(2);
    expect(rows[0]).toMatchObject({ date: "2026-12-14", what: "Bought 103 SPY", cash: -72450.8 });
    expect(rows[0].sub).toBe("$703.41");
    expect(rows[1]).toMatchObject({ what: "Sold 1 Call 780", sub: "15 Jan 2027 \u00b7 $5.50", cash: 550 });
  });
  it("expiry, assignment and exercise use the same row", () => {
    const f = (source: string, qty: number) => ({ ts: "2026-12-18T21:00:00Z", symbol: "SPY261218P00675000", qty, price: 0, cash: 0, source });
    expect(tradeRows(book({ fills: [f("OPEXP", 2)] }))[0]).toMatchObject({ what: "Expired 2 Put 675", cash: 0 });
    expect(tradeRows(book({ fills: [f("OPASN", 2)] }))[0].what).toBe("Assigned 2 Put 675");
    expect(tradeRows(book({ fills: [f("OPEXC", -2)] }))[0].what).toBe("Exercised 2 Put 675");
  });
  it("OCC symbols", () => {
    expect(parseOcc("SPY270115C00780000")).toEqual({ root: "SPY", expiry: "2027-01-15", right: "Call", strike: 780 });
    expect(legName(parseOcc("SPY270115P00672500")!)).toBe("Put 672.50");
    expect(parseOcc("SPY")).toBeNull();
  });
});

describe("settings snapshot", () => {
  // defaults and display strings as the backtest page shows them (data/mich/options-results/manifest.json at the pinned commit)
  const P = (key: string, value: string): OptionsParam => ({ key, label: key, value });
  it("renders the book's own numbers in the backtest page's wording", () => {
    const facts = settingsFacts(
      { target_dte: 35, risk_budget_pct: 0.01, lookback: 819, entropy_persistence_days: 3, signal_lag: 1, entropy_threshold: 1.5, target_put_delta: 0.15 },
      [P("target_dte", "35 days"), P("risk_budget_pct", "1.0% of NAV"), P("lookback", "819 sessions"), P("entropy_persistence_days", "3 days"), P("signal_lag", "1 session"),
        P("entropy_threshold", "1.5"), P("target_put_delta", "0.15"), P("candidate_states", "2, 3, 4")],
    );
    expect(facts.map((f) => f.value)).toEqual(["35 days", "1.0% of NAV", "819 sessions", "3 days", "1 session", "1.5", "0.15", "2, 3, 4"]);
  });
  it("shows what the book started with when it differs from the page", () => {
    expect(settingsFacts({ target_dte: 45, risk_budget_pct: 0.005 }, [P("target_dte", "35 days"), P("risk_budget_pct", "1.0% of NAV")]).map((f) => f.value)).toEqual(["45 days", "0.5% of NAV"]);
  });
});

describe("paper page markup", () => {
  const live = [book(), book({ id: 2, code: "DELTA_BUDGET_COLLAR", label: "Delta-budget collar", status: "new", value: 90000, allocated: 90000, started: "2026-12-15T14:00:00Z",
    nav: [{ date: "2026-12-15", nav: 90000, spy: 707, kind: "start" }], fills: [], positions: [], cash: 90000, next_run: "2026-12-16T15:00:00Z" })];
  it("account list: strategies by start date, then Unallocated as a muted row that is not a link", () => {
    const h = html(createElement(PaperAccountList, { books: live, ids: anchors(live), unallocated: 25000.6 }));
    expect(h).toContain("<span>Running</span><span>Return</span><span>SPY</span>");
    expect(h).toContain('href="#SPY_30D_95_110_COLLAR"');
    expect(h).toContain("+0.6%");           // return since start
    expect(h).toContain("\u2014");          // the new book: no marks yet
    expect(h.indexOf("Collar 95/110")).toBeLessThan(h.indexOf("Delta-budget collar"));
    expect(h.indexOf("Delta-budget collar")).toBeLessThan(h.indexOf("Unallocated"));
    expect(h).toMatch(/<div class="strat-row bench">.*Unallocated.*\$25,001/);
  });
  it("nothing running: no column header, only Unallocated", () => {
    const h = html(createElement(PaperAccountList, { books: [], ids: new Map(), unallocated: 1000000 }));
    expect(h).not.toContain("strat-cols");
    expect(h).toContain("$1,000,000");
  });
  it("a running strategy: headline, chart section, positions, trades, settings, Stop", () => {
    const h = html(createElement(PaperStrategy, { book: live[0], id: "SPY_30D_95_110_COLLAR", params: [{ key: "target_dte", label: "Target expiry", value: "30 days" }], onStopped: () => {}, dup: false, onSignedOut: () => {} }));
    for (const s of ['id="SPY_30D_95_110_COLLAR"', "$75,000 <span class=\"sep-dot\">", "14 Dec \u2192 15 Dec 2026", "$75,420", "SPY +1.0%", "Growth since start", "Positions", "Recent trades", "Settings", "As started on 14 Dec", "Target expiry", "30 days", ">Stop<"]) expect(h).toContain(s);
    expect(h).not.toMatch(/Lin|Log|Drawdown/);
  });
  it("a just-started book: first run line, no chart, no trades, cash row only", () => {
    const h = html(createElement(PaperStrategy, { book: live[1], id: "DELTA_BUDGET_COLLAR", params: undefined, onStopped: () => {}, dup: false, onSignedOut: () => {} }));
    expect(h).toContain("started 15 Dec 2026");
    expect(h).toContain("First run 16 Dec, 10:00 ET");
    expect(h).not.toContain("chart-block");
    expect(h).not.toContain("Recent trades");
    expect(h).not.toContain("<details");
    expect(h).toMatch(/<tr class="cash"><td>Cash<\/td><td class="q"><\/td><td>\$90,000<\/td>/);
  });
  it("a stopping book shows the plain line instead of Stop", () => {
    const h = html(createElement(PaperStrategy, { book: book({ status: "stopping", stopping_at: "2026-12-16T15:00:00Z" }), id: "A", params: undefined, onStopped: () => {}, dup: false, onSignedOut: () => {} }));
    expect(h).toContain("Stopping");
    expect(h).toContain("closes 16 Dec, 10:00 ET");
    expect(h).not.toContain(">Stop<");
  });
  it("state lines", () => {
    const out = html(createElement(PaperStatus, { state: state({ status: { state: "out_of_sync", out_of_sync: true, needs_reinit: false, since: "2026-12-14T21:05:00Z" } }) }));
    expect(out).toContain("Out of sync with Alpaca");
    expect(out).toContain("Start paused");
    expect(out).toContain("Since 14 Dec, 16:05 ET");
    const re = html(createElement(PaperStatus, { state: state({ status: { state: "needs_reinit", out_of_sync: false, needs_reinit: true, new_account: { number: "PA\u20262M", cash: 1000000 } } }) }));
    expect(re).toContain("Paper account reset");
    expect(re).toContain("New account PA\u20262M");
    expect(re).toContain("$1,000,000");
    expect(html(createElement(PaperStatus, { state: state() }))).toBe("");
  });
  it("the bar has the two tabs as links, the current one marked", () => {
    const h = html(createElement(OptionsBar, { current: "paper", theme: "light", flipTheme: () => {} }));
    expect(h).toContain('<a href="/options">backtest</a>');
    expect(h).toContain('<a href="/options/paper" aria-current="page">paper</a>');
    expect(h).toContain("appbar-tabs opt-tabs");
  });
});

describe("client", () => {
  afterEach(() => vi.unstubAllGlobals());
  const reply = (status: number, body: unknown, type: ResponseType = "basic") => {
    const r = new Response(JSON.stringify(body), { status: status || 200, headers: { "content-type": "application/json" } });
    Object.defineProperty(r, "type", { value: type });
    if (!status) Object.defineProperty(r, "status", { value: 0 }); // an opaque redirect has status 0
    return r;
  };
  it("a 401 or Access's login redirect is 'signin'; anything else wrong is 'offline'", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(401, {})));
    await expect(getPaperState()).rejects.toMatchObject({ kind: "signin" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(0, null, "opaqueredirect")));
    await expect(getPaperState()).rejects.toMatchObject({ kind: "signin" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(503, { error: {} })));
    await expect(getPaperState()).rejects.toMatchObject({ kind: "offline" });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("net"); }));
    await expect(getPaperState()).rejects.toBeInstanceOf(OptionsError);
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, { nonsense: true })));
    await expect(getPaperState()).rejects.toMatchObject({ kind: "offline" });
  });
  it("Start posts JSON with the strategy and amount only, and maps the answers", async () => {
    const m = vi.fn(async () => reply(200, { status: "accepted" }));
    vi.stubGlobal("fetch", m);
    expect(await startPaper("A", 75000)).toEqual({ ok: true, pending: false });
    const [url, init] = m.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/options/paper/start");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ strategy: "A", amount: 75000 });
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
    vi.stubGlobal("fetch", vi.fn(async () => reply(202, { status: "pending" })));
    expect(await startPaper("A", 1)).toEqual({ ok: true, pending: true });
    vi.stubGlobal("fetch", vi.fn(async () => reply(422, { error: { code: "below_minimum", message: "amount is below the minimum" } })));
    expect(await startPaper("A", 1)).toEqual({ ok: false, kind: "refused", message: "amount is below the minimum" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(401, {})));
    expect(await startPaper("A", 1)).toMatchObject({ ok: false, kind: "signin" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(0, null, "opaqueredirect")));
    expect(await stopPaper(3)).toMatchObject({ ok: false, kind: "signin" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(503, { error: { message: "The paper trader is not available right now." } })));
    expect(await reinitPaper()).toEqual({ ok: false, kind: "down", message: "The paper trader is not available right now." });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("net"); }));
    expect(await stopPaper(3)).toMatchObject({ ok: false, kind: "down" });
  });
  it("Stop and Re-initialise send the documented bodies", async () => {
    const m = vi.fn(async () => reply(200, { status: "accepted" }));
    vi.stubGlobal("fetch", m);
    await stopPaper(7); await reinitPaper();
    expect(JSON.parse((m.mock.calls[0] as unknown as [string, RequestInit])[1].body as string)).toEqual({ book: 7 });
    expect(JSON.parse((m.mock.calls[1] as unknown as [string, RequestInit])[1].body as string)).toEqual({ confirm: "reinit" });
  });
});

describe("fixes from the independent review", () => {
  afterEach(() => vi.unstubAllGlobals());
  const reply = (status: number, body: unknown, ct = "application/json") =>
    new Response(typeof body === "string" ? body : JSON.stringify(body), { status, headers: { "content-type": ct } });
  it("a 200 that is not the API's own answer is not an accepted command", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, "<html>sign in</html>", "text/html")));
    expect(await startPaper("A", 1)).toMatchObject({ ok: false, kind: "down" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, { something: "else" })));
    expect(await stopPaper(1)).toMatchObject({ ok: false, kind: "down" });
  });
  it("Stop's answer carries the book's status (the API merges the trader's result over its own `status`): stopping and stopped are accepted, for Stop only", async () => {
    for (const status of ["stopping", "stopped"]) {
      vi.stubGlobal("fetch", vi.fn(async () => reply(200, { status, book: 1, message: "x" })));
      expect(await stopPaper(1)).toEqual({ ok: true, pending: false });
      expect(await startPaper("A", 1)).toMatchObject({ ok: false, kind: "down" });
      expect(await reinitPaper()).toMatchObject({ ok: false, kind: "down" });
    }
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, { status: "refused" })));
    for (const run of [() => stopPaper(1), () => startPaper("A", 1), () => reinitPaper()]) expect(await run()).toMatchObject({ ok: false, kind: "down" });
    vi.stubGlobal("fetch", vi.fn(async () => reply(422, { error: { code: "refused", message: "no running book with that id" } })));
    expect(await stopPaper(1)).toEqual({ ok: false, kind: "refused", message: "no running book with that id" });
  });
  it("a snapshot missing a key the pages read is 'offline', not a crash", async () => {
    const partial = { schema: 1, books: [], status: { state: "ok" }, unallocated: 5, trader: { alive: true }, minimums: { strategies: {} } };
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, partial)));
    await expect(getPaperState()).resolves.toMatchObject({ unallocated: 5 });
    for (const drop of ["trader", "minimums", "unallocated", "status"]) {
      const bad: Record<string, unknown> = { ...partial }; delete bad[drop];
      vi.stubGlobal("fetch", vi.fn(async () => reply(200, bad)));
      await expect(getPaperState()).rejects.toMatchObject({ kind: "offline" });
    }
    vi.stubGlobal("fetch", vi.fn(async () => reply(200, { ...partial, minimums: { strategies: null } })));
    await expect(getPaperState()).rejects.toMatchObject({ kind: "offline" });
  });
  it("a pasted decimal amount keeps its dollars, not its cents", () => {
    expect(cleanAmount("$1,234.56")).toBe("1234");
    expect(cleanAmount("00072100.99")).toBe("72100");
    expect(cleanAmount("1e21")).toBe("121");
    expect(cleanAmount("0")).toBe("");
  });
  it("a fill stamped midnight UTC is that date, not the evening before in New York", () => {
    expect(etDay("2026-12-18T00:00:00Z")).toBe("2026-12-18");
    expect(etDay("2026-12-18T03:00:00Z")).toBe("2026-12-17");
  });
  it("an option position that is not an OCC symbol uses the API's own strike, right and expiry", () => {
    const b = book({ positions: [{ symbol: "SPY1 261218C00775000", kind: "option", right: "call", strike: 775, expiry: "2026-12-18", qty: -2, avg_price: 1, mark: 1, value: -200 }] });
    const rows = positionRows(b, "2026-12-14");
    expect(rows[0]).toMatchObject({ name: "Call 775", qty: -2, value: -200 });
    expect(rows.length).toBe(2); // the leg and Cash: Stop's 'closes N positions' agrees with the table
  });
  it("an expired leg that is still held reads 0 days, not a negative number", () => {
    const b = book({ positions: [{ symbol: "SPY261211C00775000", kind: "option", right: "call", strike: 775, expiry: "2026-12-11", qty: -2, avg_price: 1, mark: 1, value: -200 }] });
    expect(positionRows(b, "2026-12-14")[0].sub).toContain("0 days");
  });
  it("two books of one strategy are told apart by their start day, in the list, the title and the Stop confirm", () => {
    const a = book({ id: 1, started: "2026-11-18T15:00:00Z" }), c = book({ id: 2, started: "2026-12-14T15:00:00Z" });
    const list = html(createElement(PaperAccountList, { books: [a, c], ids: anchors([a, c]), unallocated: 1000 }));
    expect(list).toContain("from 18 Nov");
    expect(list).toContain("from 14 Dec");
    const one = html(createElement(PaperAccountList, { books: [a], ids: anchors([a]), unallocated: 1000 }));
    expect(one).not.toContain("from ");
    const t = html(createElement(PaperStrategy, { book: c, id: "X-2", dup: true, params: undefined, onStopped: () => {}, onSignedOut: () => {} }));
    expect(t).toContain("from 14 Dec");
  });
});

