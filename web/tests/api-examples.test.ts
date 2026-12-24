import { readdirSync, readFileSync } from "node:fs";
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DELETE, GET, POST } from "../app/api/[...path]/route";
import { getOptionsMeta, getOptionsResult, benchName, builtinsOf, hasResult, mineOf, OptionsError, resolveSelection } from "../lib/options";
import type { OptionsMeta, OptionsResult } from "../lib/options";
import { ComposeError, deleteStrategy, getRun, getSaved, getTemplates, pollRun, previewSpec, runToResult, saveStrategy, startRun } from "../lib/compose";
import type { Job, Limits, Preview, Saved, Spec, Template } from "../lib/compose";
import { figures, getPaperState, liveBooks, positionRows, reinitPaper, startPaper, startView, stopPaper, tradeRows } from "../lib/paper";
import type { PaperState } from "../lib/paper";
import { allExamples, fits, replay } from "./examples";

// The shared examples (api-examples/, repo root): the API's own tests build each answer and must equal its file; here the same files are
// loaded, checked against the types in lib/ (`fits` does not compile if a type and an example disagree) and played back through the clients.
import metaEx from "../../api-examples/options/meta.json";
import metaDownEx from "../../api-examples/options/meta-worker-down.json";
import metaMineEx from "../../api-examples/options/meta-with-saved.json";
import metaUnavailableEx from "../../api-examples/options/meta-unavailable.json";
import resultEx from "../../api-examples/options/result.json";
import resultMineEx from "../../api-examples/options/result-saved.json";
import resultUnknownEx from "../../api-examples/options/result-unknown-strategy.json";
import unauthorizedEx from "../../api-examples/errors/unauthorized.json";
import forbiddenEx from "../../api-examples/errors/forbidden.json";
import templatesEx from "../../api-examples/composer/templates.json";
import previewCollarEx from "../../api-examples/composer/preview-collar.json";
import previewMixEx from "../../api-examples/composer/preview-mix.json";
import previewPscEx from "../../api-examples/composer/preview-psc.json";
import previewQqqEx from "../../api-examples/composer/preview-qqq-collar.json";
import previewNoSpotEx from "../../api-examples/composer/preview-no-spot.json";
import previewRefusedEx from "../../api-examples/composer/preview-refused.json";
import runQueuedEx from "../../api-examples/composer/run-queued.json";
import runDoneEx from "../../api-examples/composer/run-done.json";
import runFailedEx from "../../api-examples/composer/run-failed.json";
import runUnknownEx from "../../api-examples/composer/run-unknown.json";
import strategiesEmptyEx from "../../api-examples/composer/strategies-empty.json";
import strategiesRunningEx from "../../api-examples/composer/strategies-running.json";
import strategiesMixedEx from "../../api-examples/composer/strategies-done-and-failed.json";
import strategySavedEx from "../../api-examples/composer/strategy-saved.json";
import strategyTakenEx from "../../api-examples/composer/strategy-name-taken.json";
import strategyAlreadyEx from "../../api-examples/composer/strategy-already-saved.json";
import strategyDeletedEx from "../../api-examples/composer/strategy-deleted.json";
import saveUnavailableEx from "../../api-examples/composer/save-unavailable.json";
import stateEx from "../../api-examples/paper/state.json";
import stateSilentEx from "../../api-examples/paper/state-trader-silent.json";
import stateSyncEx from "../../api-examples/paper/state-out-of-sync.json";
import stateReinitEx from "../../api-examples/paper/state-needs-reinit.json";
import stateUnavailableEx from "../../api-examples/paper/state-unavailable.json";
import startAcceptedEx from "../../api-examples/paper/start-accepted.json";
import startPendingEx from "../../api-examples/paper/start-pending.json";
import startBelowEx from "../../api-examples/paper/start-below-minimum.json";
import startRefusedEx from "../../api-examples/paper/start-refused-by-trader.json";
import startSilentEx from "../../api-examples/paper/start-trader-silent.json";
import stopAcceptedEx from "../../api-examples/paper/stop-accepted.json";
import stopStoppedEx from "../../api-examples/paper/stop-stopped.json";
import stopUnknownEx from "../../api-examples/paper/stop-unknown-book.json";
import reinitAcceptedEx from "../../api-examples/paper/reinit-accepted.json";
import reinitNotNeededEx from "../../api-examples/paper/reinit-not-needed.json";

afterEach(() => vi.unstubAllGlobals());

describe("the examples as files", () => {
  const all = allExamples();
  it("are all in the folder, each with the request, the status and the body", () => {
    expect(Object.keys(all).length).toBeGreaterThanOrEqual(40);
    for (const [name, ex] of Object.entries(all)) {
      expect(ex.request, name).toMatch(/^(GET|POST|DELETE) \/api\/options\/[\w/?=&-]+$/);
      expect(typeof ex.status, name).toBe("number");
      expect(ex.body, name).toBeTypeOf("object");
      expect("sent" in ex, name).toBe(ex.request.startsWith("POST"));
    }
  });
  it("only ask for routes the proxy lets through (the real route handlers, with the API stubbed)", async () => {
    for (const [name, ex] of Object.entries(all)) {
      const m = vi.fn(async () => new Response("{}", { status: 200, headers: { "content-type": "application/json" } }));
      vi.stubGlobal("fetch", m);
      const [method, target] = ex.request.split(" ");
      const url = new URL(target, "http://mich.example"), path = url.pathname.replace(/^\/api\//, "").split("/");
      const ctx = { params: Promise.resolve({ path }) };
      const headers = { "cf-access-jwt-assertion": "t", "content-type": "application/json" };
      const res = method === "GET" ? await GET(new NextRequest(url, { headers }), ctx)
        : method === "POST" ? await POST(new NextRequest(url, { method, headers, body: JSON.stringify(ex.sent) }), ctx)
          : await DELETE(new NextRequest(url, { method, headers }), ctx);
      expect(res.status, `${name}: ${ex.request}`).toBe(200);
      expect(m, name).toHaveBeenCalledTimes(1);
      const [to, init] = m.mock.calls[0] as unknown as [string, { method?: string; body?: string }];
      expect(String(to), name).toContain(`/api/options/${path.slice(1).join("/")}`);
      expect(init.method ?? "GET", name).toBe(method);
      if (method === "POST") expect(JSON.parse(init.body as string), name).toEqual(ex.sent);
    }
  });
  it("is used by a test: no example file sits in the folder unread (an example agreed first, before its page, is listed in pending.txt)", () => {
    const pending = new Set(readFileSync(new URL("../../api-examples/pending.txt", import.meta.url), "utf8").split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("#")));
    const sources = readdirSync(new URL(".", import.meta.url)).filter((f) => f.endsWith(".test.ts")).map((f) => readFileSync(new URL(f, import.meta.url), "utf8")).join("\n");
    const unused = Object.keys(all).filter((n) => !sources.includes(`api-examples/${n}.json`) && !pending.has(n));
    expect(unused).toEqual([]);
  });
});

describe("options: meta and result", () => {
  it("fit the types and drive the page's selection", () => {
    const meta = fits<OptionsMeta>(metaEx.body);
    expect(meta.periods.map((p) => p.id)).toEqual(["2020", "2019-2020"]);
    expect(builtinsOf(meta).map((s) => s.key)).toEqual(["SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD"]);
    expect(mineOf(meta)).toEqual([]);
    expect(resolveSelection(meta, {}, null)).toEqual({ s: "SPY_30D_95_110_COLLAR", p: "2020" });
    expect(hasResult(meta, "TREND_PUT_SPREAD", "2019-2020")).toBe(true);
    expect(meta.summary["2020"].SPY_BUY_HOLD).toMatchObject({ cagr: expect.any(Number), max_dd: expect.any(Number) });
    expect(meta.composer).toMatchObject({ enabled: false, worker_up: false });
    const r = fits<OptionsResult>(resultEx.body);
    expect(r.series.dates).toHaveLength(r.range.sessions);
    expect(r.series.portfolio).toHaveLength(r.range.sessions);
    expect(benchName(r)).toBe("SPY");
    expect(r.strategy.key).toBe("SPY_30D_95_110_COLLAR");
  });
  it("say 'the composer is there but its worker is down', and list the saved strategies with each period's state", () => {
    expect(fits<OptionsMeta>(metaDownEx.body).composer).toMatchObject({ enabled: true, worker_up: false });
    const meta = fits<OptionsMeta>(metaMineEx.body);
    expect(meta.composer).toMatchObject({ enabled: true, worker_up: true });
    expect(mineOf(meta).map((s) => [s.label, s.underlying, s.runs])).toEqual([
      ["Put spread", "SPY", { "2019-2020": "failed", "2020": "failed" }],
      ["My collar", "SPY", { "2019-2020": "done", "2020": "done" }],
    ]);
    const done = mineOf(meta)[1];
    expect(hasResult(meta, done.key, "2020")).toBe(true);
    expect(hasResult(meta, mineOf(meta)[0].key, "2020")).toBe(false);   // a failed one has no result: the picker shows a dash
    expect(fits<OptionsResult>(resultMineEx.body).strategy.key).toBe(done.key);
  });
  it("are fetched from the addresses the examples were asked at, and read back as they were sent", async () => {
    expect(await replay(metaEx, () => getOptionsMeta())).toEqual(metaEx.body);
    expect(await replay(resultEx, () => getOptionsResult({ s: "SPY_30D_95_110_COLLAR", p: "2020" }))).toEqual(resultEx.body);
  });
  it("are 'signed out' for a 401, and 'offline' for a refusal, an unavailable answer or an unknown strategy", async () => {
    await expect(replay(unauthorizedEx, () => getOptionsMeta())).rejects.toMatchObject({ kind: "signin" });
    await expect(replay(forbiddenEx, () => getOptionsMeta())).rejects.toBeInstanceOf(OptionsError);
    await expect(replay(metaUnavailableEx, () => getOptionsMeta())).rejects.toMatchObject({ kind: "offline" });
    await expect(replay(resultUnknownEx, () => getOptionsResult({ s: "NOPE", p: "2020" }))).rejects.toMatchObject({ kind: "offline" });
  });
});

describe("composer: templates, previews, runs, saved strategies", () => {
  it("templates and their limits fit the types", async () => {
    const { templates, limits } = templatesEx.body;
    const t = fits<Template[]>(templates);
    fits<Limits>(limits);
    expect(t.map((x) => x.id)).toEqual(["collar", "cc", "psc", "blank"]);
    expect((await replay(templatesEx, () => getTemplates())).templates).toHaveLength(4);
  });
  it.each([["collar", previewCollarEx], ["mix", previewMixEx], ["psc", previewPscEx], ["qqq", previewQqqEx], ["no spot", previewNoSpotEx]])("the preview of %s fits and is what previewSpec returns", async (_name, ex) => {
    const p = fits<Preview>(ex.body);
    expect(p.curve).toHaveLength(121);
    expect(p.code_line.startsWith(`${p.underlying} \u00b7 `)).toBe(true);   // the index leads the line, as the page's words assume
    const got = await replay(ex, () => previewSpec(fits<Spec>(ex.sent.spec)));
    expect(got).toEqual({ preview: ex.body });
  });
  it("a preview without a price has no spot and no minimum, and still has the shape", () => {
    const p = fits<Preview>(previewNoSpotEx.body);
    expect(p.spot).toBeNull();
    expect(p.min_capital.amount).toBeNull();
    expect(p.min_capital.reason).toEqual(expect.any(String));
    expect(p.curve).toHaveLength(121);
  });
  it("a refused spec comes back as facts, all blocking, with the first as the message", async () => {
    const got = await replay(previewRefusedEx, () => previewSpec(fits<Spec>(previewRefusedEx.sent.spec)));
    expect(got).toEqual({ refused: { message: "Needs 100 shares per short call", facts: [{ leg: 0, text: "Needs 100 shares per short call", blocking: true }] } });
  });
  it("a run: queued, then done with its result, or failed with a short reason; a lost one is a 404", async () => {
    const queued = fits<Job>(runQueuedEx.body), done = fits<Job>(runDoneEx.body), failed = fits<Job>(runFailedEx.body);
    expect([queued.status, done.status, failed.status]).toEqual(["queued", "done", "failed"]);   // `fits` reads status as a string: the words are pinned here
    expect(queued.result).toBeUndefined();
    expect(fits<OptionsResult>(runDoneEx.body.result).period.id).toBe("custom");
    expect(failed.error).toEqual(expect.any(String));
    expect(await replay(runQueuedEx, () => startRun({ spec: fits<Spec>(runQueuedEx.sent.spec) }, runQueuedEx.sent.from, runQueuedEx.sent.to))).toEqual(runQueuedEx.body);
    expect(await replay(runDoneEx, () => getRun(done.id))).toEqual(runDoneEx.body);
    await expect(replay(runUnknownEx, () => getRun("0123456789abcdef"))).rejects.toMatchObject({ kind: "refused", status: 404, code: "unknown_job" });
  });
  it("following a run ends with the result of a done one and with the job of a failed one", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, ok: true, type: "basic", json: async () => runDoneEx.body })));
    const seen: string[] = [];
    const job = await pollRun(fits<Job>(runQueuedEx.body), new AbortController().signal, (j) => seen.push(j.status), 1);
    expect(seen).toEqual(["queued", "done"]);
    expect(job.result?.strategy.label).toBe("Collar 95/110");
    const r = await runToResult({ spec: fits<Spec>(runQueuedEx.sent.spec) }, "2020-01-02", "2020-12-31", new AbortController().signal);
    expect(r.range.from).toBe("2020-02-03");
    vi.stubGlobal("fetch", vi.fn(async () => ({ status: 200, ok: true, type: "basic", json: async () => runFailedEx.body })));
    await expect(runToResult({ spec: fits<Spec>(runQueuedEx.sent.spec) }, "2020-01-02", "2020-12-31", new AbortController().signal)).rejects.toThrow(/timeout/i);
  });
  it("saved strategies: none, running, done and failed, with each period's state", async () => {
    expect(fits<Saved[]>(strategiesEmptyEx.body.strategies)).toEqual([]);
    const running = fits<Saved[]>(strategiesRunningEx.body.strategies);
    expect(running.map((s) => Object.values(s.runs).map((r) => r.status).sort())).toEqual([["queued", "running"]]);
    const mixed = fits<Saved[]>(strategiesMixedEx.body.strategies);
    expect(mixed.map((s) => [s.name, [...new Set(Object.values(s.runs).map((r) => r.status))]])).toEqual([["My collar", ["done"]], ["Put spread", ["failed"]]]);
    expect(Object.values(mixed[0].runs).every((r) => typeof r.cagr === "number" && typeof r.max_dd === "number")).toBe(true);
    expect(Object.values(mixed[1].runs).every((r) => r.cagr === null && typeof r.error === "string")).toBe(true);
    expect(mixed[0].code_line.startsWith("SPY \u00b7 ")).toBe(true);
    expect((await replay(strategiesMixedEx, () => getSaved())).strategies).toHaveLength(2);
  });
  it("saving, the name taken, deleting, and a composer that is not set up", async () => {
    const saved = await replay(strategySavedEx, () => saveStrategy(fits<Spec>(strategySavedEx.sent.spec), strategySavedEx.sent.name));
    expect(fits<Saved>(strategySavedEx.body)).toEqual(saved);
    await expect(replay(strategyTakenEx, () => saveStrategy(fits<Spec>(strategyTakenEx.sent.spec), strategyTakenEx.sent.name)))
      .rejects.toMatchObject({ kind: "refused", status: 409, code: "name_taken" });
    await expect(replay(strategyAlreadyEx, () => saveStrategy(fits<Spec>(strategyAlreadyEx.sent.spec), strategyAlreadyEx.sent.name)))
      .rejects.toMatchObject({ kind: "refused", status: 409, code: "already_saved" });
    expect(await replay(strategyDeletedEx, () => deleteStrategy("MINE_0000000B"))).toEqual({ deleted: "MINE_0000000B" });
    await expect(replay(saveUnavailableEx, () => saveStrategy(fits<Spec>(saveUnavailableEx.sent.spec), "Mine"))).rejects.toMatchObject({ kind: "offline", status: 503 });
    await expect(replay(saveUnavailableEx, () => saveStrategy(fits<Spec>(saveUnavailableEx.sent.spec), "Mine"))).rejects.toBeInstanceOf(ComposeError);
  });
});

describe("paper: the state and the answers to Start, Stop and Re-init", () => {
  const state = fits<PaperState>(stateEx.body);
  const COLLAR = "SPY_30D_95_110_COLLAR";
  it("the state fits the type and the page's helpers read its book", () => {
    expect(liveBooks(state).map((b) => b.code)).toEqual([COLLAR]);
    const b = state.books[0];
    expect(startView(state, COLLAR).kind).toBe("running");
    expect(startView(state, "CONDITIONAL_BXMC")).toEqual({ kind: "paused", why: "room", min: 147834, free: 100000 });
    expect(startView(state, "TREND_PUT_SPREAD")).toEqual({ kind: "paused", why: "unavailable" });
    expect(positionRows(b, "2026-12-15").map((r) => r.name)).toEqual(["SPY", "Put 650", "Call 780", "Cash"]);
    expect(tradeRows(b).map((t) => t.what)).toEqual(["Bought 1 Put 650", "Sold 1 Call 780", "Bought 103 SPY"]);
    expect(figures(b)).toMatchObject({ value: 76111.3, lastDate: "2026-12-15" });
    expect(figures(b).ret).toBeCloseTo(0.0148, 4);
    expect(state.books.map((x) => x.status)).toEqual(["running", "stopped"]);   // a stopped book stays in the list, and is not live
  });
  it("only uses the words the page switches on (a union is a plain string to `fits`)", () => {
    for (const ex of [stateEx, stateSilentEx, stateSyncEx, stateReinitEx]) {
      const s = fits<PaperState>(ex.body);
      expect(["ok", "out_of_sync", "needs_reinit"]).toContain(s.status.state);
      s.books.forEach((b) => expect(["new", "running", "stopping", "stopped"]).toContain(b.status));
      s.books.flatMap((b) => b.positions).forEach((p) => { expect(["stock", "option"]).toContain(p.kind); expect([null, "call", "put"]).toContain(p.right); });
    }
    for (const ex of [strategiesRunningEx, strategiesMixedEx, strategySavedEx]) {
      const list = "strategies" in ex.body ? ex.body.strategies : [ex.body];
      list.forEach((s) => Object.values(s.runs).forEach((r) => expect(["pending", "queued", "running", "done", "failed"]).toContain(r.status)));
    }
    for (const ex of [previewCollarEx, previewMixEx, previewPscEx, previewQqqEx]) {
      fits<Preview>(ex.body).legs.forEach((l) => { expect(["buy", "sell"]).toContain(l.side); expect(["put", "call"]).toContain(l.type); });
    }
  });
  it("its other states pause Start: a silent trader, out of sync, an account to re-initialise", async () => {
    expect(startView(fits<PaperState>(stateSilentEx.body), "CONDITIONAL_BXMC")).toEqual({ kind: "paused", why: "trader" });
    expect(startView(fits<PaperState>(stateSyncEx.body), "CONDITIONAL_BXMC")).toEqual({ kind: "paused", why: "sync" });
    expect(startView(fits<PaperState>(stateReinitEx.body), "CONDITIONAL_BXMC")).toEqual({ kind: "paused", why: "reinit" });
    expect(stateReinitEx.body.status.archives_books).toBe(1);
    expect(await replay(stateEx, () => getPaperState())).toEqual(stateEx.body);
    await expect(replay(stateUnavailableEx, () => getPaperState())).rejects.toMatchObject({ kind: "offline" });
  });
  it("Start: accepted, still pending, below the minimum, refused by the trader, trader silent", async () => {
    const send = (ex: { request: string; status: number; sent: { strategy: string; amount: number }; body: unknown }) => replay(ex, () => startPaper(ex.sent.strategy, ex.sent.amount));
    expect(await send(startAcceptedEx)).toEqual({ ok: true, pending: false });
    expect(await send(startPendingEx)).toEqual({ ok: true, pending: true });
    expect(await send(startBelowEx)).toEqual({ ok: false, kind: "refused", message: "amount is below the minimum for this strategy: 73,920" });
    expect(await send(startRefusedEx)).toMatchObject({ ok: false, kind: "refused", message: expect.stringContaining("cannot open a leg") });
    expect(await send(startSilentEx)).toMatchObject({ ok: false, kind: "down", message: "The paper trader has not reported for a while, so nothing was sent." });
  });
  it("Stop and Re-init: accepted, no such book, not needed", async () => {
    // the API's answer to Stop says "stopping" (or "stopped"), not "accepted": the trader's book status is merged over it
    expect(stopAcceptedEx.body.status).toBe("stopping");
    expect(await replay(stopAcceptedEx, () => stopPaper(stopAcceptedEx.sent.book))).toEqual({ ok: true, pending: false });
    expect(await replay(stopStoppedEx, () => stopPaper(stopStoppedEx.sent.book))).toEqual({ ok: true, pending: false });
    expect(await replay(stopUnknownEx, () => stopPaper(stopUnknownEx.sent.book))).toMatchObject({ ok: false, kind: "refused" });
    expect(await replay(reinitAcceptedEx, () => reinitPaper())).toEqual({ ok: true, pending: false });
    expect(await replay(reinitNotNeededEx, () => reinitPaper())).toMatchObject({ ok: false, kind: "refused" });
  });
});
