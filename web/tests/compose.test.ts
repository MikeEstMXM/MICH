import { afterEach, describe, expect, it, vi } from "vitest";
import type { Job, Spec } from "../lib/compose";
import { ComposeError, deleteStrategy, getRun, pollRun, previewSpec, runToResult, saveStrategy, startRun } from "../lib/compose";
import { alignOverlay } from "../lib/overlay";
import type { OptionsResult } from "../lib/options";
import { benchName } from "../lib/options";
import type { Stats } from "../lib/types";

afterEach(() => vi.unstubAllGlobals());

const spec: Spec = { version: 2, core: { pct: 100 }, dte: 30, legs: [], when: {} };
const reply = (status: number, body: unknown, extra: Partial<Response> = {}) => ({ status, ok: status >= 200 && status < 300, type: "basic", json: async () => body, ...extra }) as unknown as Response;
const stub = (...answers: (Response | Error)[]) => {
  const f = vi.fn(async () => { const a = answers.length > 1 ? answers.shift()! : answers[0]; if (a instanceof Error) throw a; return a; });
  vi.stubGlobal("fetch", f);
  return f;
};
const sentBody = (f: ReturnType<typeof stub>, n = 0) => JSON.parse(((f.mock.calls[n] as unknown[])[1] as { body: string }).body);
const job = (over: Partial<Job> = {}): Job => ({ id: "0123456789abcdef", status: "queued", ahead: 0, started_at: null, error: null, ...over });

describe("the composer client", () => {
  it("posts the spec to preview and returns the preview", async () => {
    const f = stub(reply(200, { sentence: "Hold SPY." }));
    const r = await previewSpec(spec);
    expect("preview" in r && r.preview.sentence).toBe("Hold SPY.");
    expect(String((f.mock.calls[0] as unknown[])[0])).toBe("/api/options/preview");
    expect(((f.mock.calls[0] as unknown[])[1] as { method: string }).method).toBe("POST");
    expect(sentBody(f)).toEqual({ spec });
  });
  it("sends the sign-in-safe request: no redirect following, no cache, JSON both ways", async () => {
    const f = stub(reply(200, {}));
    await previewSpec(spec);
    expect((f.mock.calls[0] as unknown[])[1]).toMatchObject({ redirect: "manual", cache: "no-store", headers: { Accept: "application/json", "Content-Type": "application/json" } });
  });
  it("turns a refused spec (422 invalid_spec) into facts, not an error", async () => {
    stub(reply(422, { error: { code: "invalid_spec", message: "Needs 100 shares per short call", facts: [{ leg: 1, text: "Needs 100 shares per short call", blocking: true }] } }));
    const r = await previewSpec(spec);
    expect(r).toEqual({ refused: { message: "Needs 100 shares per short call", facts: [{ leg: 1, text: "Needs 100 shares per short call", blocking: true }] } });
  });
  it("tells a lapsed Access session (401 or an opaque redirect) from an unreachable server", async () => {
    stub(reply(401, {}));
    await expect(previewSpec(spec)).rejects.toMatchObject({ kind: "signin" });
    stub(reply(200, null, { type: "opaqueredirect" }));
    await expect(previewSpec(spec)).rejects.toMatchObject({ kind: "signin" });
    stub(new Error("down"));
    await expect(previewSpec(spec)).rejects.toMatchObject({ kind: "offline" });
    stub(reply(503, { error: { code: "composer_unavailable", message: "The strategy composer is not available right now." } }));
    await expect(previewSpec(spec)).rejects.toMatchObject({ kind: "offline", status: 503 });
    stub(reply(200, "not an object"));
    await expect(previewSpec(spec)).rejects.toMatchObject({ kind: "offline" });
  });
  it("lets a cancelled request through as an abort, not as 'offline'", async () => {
    stub(Object.assign(new Error("aborted"), { name: "AbortError" }));
    await expect(previewSpec(spec)).rejects.toMatchObject({ name: "AbortError" });
  });
  it("starts a run with a spec or a saved id, and the dates", async () => {
    const f = stub(reply(202, job()));
    await startRun({ spec }, "2016-01-04", "2023-12-29");
    expect(sentBody(f)).toEqual({ spec, from: "2016-01-04", to: "2023-12-29" });
    await startRun({ strategy: "MINE_0A1B2C3D" }, "2020-01-02", "2020-12-31");
    expect(sentBody(f, 1)).toEqual({ strategy: "MINE_0A1B2C3D", from: "2020-01-02", to: "2020-12-31" });
  });
  it("saves a new strategy, overwrites one by id, and deletes by id", async () => {
    const f = stub(reply(201, { id: "MINE_0A1B2C3D" }));
    await saveStrategy(spec, "Mine");
    expect(sentBody(f)).toEqual({ name: "Mine", spec });
    await saveStrategy(spec, "Mine", "MINE_0A1B2C3D");
    expect(sentBody(f, 1)).toEqual({ id: "MINE_0A1B2C3D", name: "Mine", spec });
    await deleteStrategy("MINE_0A1B2C3D");
    expect(String((f.mock.calls[2] as unknown[])[0])).toBe("/api/options/strategies/MINE_0A1B2C3D");
    expect(((f.mock.calls[2] as unknown[])[1] as { method: string }).method).toBe("DELETE");
  });
  it("shows the API's message for a name that is taken", async () => {
    stub(reply(409, { error: { code: "name_taken", message: "You already have a strategy called 'X'." } }));
    await expect(saveStrategy(spec, "X")).rejects.toMatchObject({ kind: "refused", status: 409, message: "You already have a strategy called 'X'." });
  });
});

describe("following a run", () => {
  const ctl = () => new AbortController().signal;
  it("reports queue position, running, then returns the finished job with its result", async () => {
    stub(reply(200, job({ status: "queued", ahead: 1 })), reply(200, job({ status: "running", started_at: "2026-12-14T10:00:00Z" })), reply(200, job({ status: "done", result: { amount: 10000 } as OptionsResult })));
    const seen: string[] = [];
    const done = await pollRun(job({ ahead: 2 }), ctl(), (j) => seen.push(`${j.status}:${j.ahead}`), 0);
    expect(done.status).toBe("done");
    expect(done.result?.amount).toBe(10000);
    expect(seen).toEqual(["queued:2", "queued:1", "running:0", "done:0"]);
  });
  it("fetches the result of a job that was done at once (cached)", async () => {
    const f = stub(reply(200, job({ status: "done", result: { amount: 10000 } as OptionsResult })));
    const done = await pollRun(job({ status: "done", cached: true }), ctl(), () => {}, 0);
    expect(done.result?.amount).toBe(10000);
    expect(f).toHaveBeenCalledTimes(1);
  });
  it("returns a failed job with the reason", async () => {
    stub(reply(200, job({ status: "failed", error: "timed out after 4 minutes" })));
    const done = await pollRun(job(), ctl(), () => {}, 0);
    expect(done).toMatchObject({ status: "failed", error: "timed out after 4 minutes" });
  });
  it("lives through a hiccup, gives up after five in a row, and on a job the worker forgot", async () => {
    stub(new Error("blip"), reply(200, job({ status: "done", result: { amount: 1 } as OptionsResult })));
    expect((await pollRun(job(), ctl(), () => {}, 0)).status).toBe("done");
    stub(new Error("down"));
    await expect(pollRun(job(), ctl(), () => {}, 0)).rejects.toBeInstanceOf(ComposeError);
    const f = stub(reply(404, { error: { code: "unknown_job", message: "No such run." } }));
    await expect(pollRun(job(), ctl(), () => {}, 0)).rejects.toMatchObject({ status: 404 });
    expect(f).toHaveBeenCalledTimes(1);
  });
  it("stops asking when cancelled", async () => {
    const c = new AbortController();
    const f = stub(reply(200, job({ status: "running" })));
    const p = pollRun(job(), c.signal, () => {}, 50);
    c.abort();
    await expect(p).rejects.toMatchObject({ name: "AbortError" });
    expect(f.mock.calls.length).toBeLessThanOrEqual(1);
  });
  it("asks for one job by id", async () => {
    const f = stub(reply(200, job()));
    await getRun("0123456789abcdef");
    expect(String((f.mock.calls[0] as unknown[])[0])).toBe("/api/options/run/0123456789abcdef");
  });
  it("runToResult returns the result, or says why not", async () => {
    stub(reply(202, job({ status: "done" })), reply(200, job({ status: "done", result: { amount: 10000 } as OptionsResult })));
    expect((await runToResult({ spec }, "2016-01-04", "2023-12-29", ctl())).amount).toBe(10000);
    stub(reply(202, job({ status: "failed", error: "the worker stopped, try again" })));
    await expect(runToResult({ spec }, "2016-01-04", "2023-12-29", ctl())).rejects.toMatchObject({ message: "the worker stopped, try again" });
  });
});

describe("overlay alignment", () => {
  const st = { total_return: 1 } as unknown as Stats;
  const res = (dates: string[], nav: number[]): OptionsResult => ({
    amount: 10000, strategy: { key: "A", label: "A" }, benchmark: { key: "B", label: "B" }, period: { id: "p", label: "p" }, range: { from: dates[0], to: dates[dates.length - 1], sessions: dates.length },
    series: { dates, portfolio: nav, benchmark: nav, drawdown: nav.map(() => 0), benchmark_drawdown: nav.map(() => 0) }, stats: { portfolio: st, benchmark: st },
  });
  const days = ["2020-01-02", "2020-01-03", "2020-01-06"];
  it("takes another strategy's line over exactly the same sessions", () => {
    const o = alignOverlay(res(days, [10000, 10100, 10200]), res(days, [10000, 10050, 9900]), "Other");
    expect(o).toMatchObject({ label: "Other", portfolio: [10000, 10050, 9900], stats: st });
  });
  it("scales it to start with the base", () => {
    const o = alignOverlay(res(days, [10000, 10100, 10200]), res(days, [20000, 21000, 19800]), "Other");
    expect(o?.portfolio).toEqual([10000, 10500, 9900]);
  });
  it("refuses another set of sessions (its stats would not compare)", () => {
    expect(alignOverlay(res(days, [1, 2, 3]), res(days.slice(1), [1, 2]), "O")).toBeNull();
    expect(alignOverlay(res(days, [1, 2, 3]), res(["2020-01-02", "2020-01-04", "2020-01-06"], [1, 2, 3]), "O")).toBeNull();
    expect(alignOverlay(res(days, [1, 2, 3]), res(days, [1, NaN, 3]), "O")).toBeNull();
  });
});

describe("benchName", () => {
  it("is the symbol of a result's buy-and-hold benchmark, SPY when it cannot tell", () => {
    expect(benchName({ benchmark: { key: "QQQ_BUY_HOLD" } })).toBe("QQQ");
    expect(benchName({ benchmark: { key: "SPY_BUY_HOLD" } })).toBe("SPY");
    expect(benchName({ benchmark: { key: "SOMETHING_ELSE" } })).toBe("SPY");
  });
});
