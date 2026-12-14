import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET, dynamic } from "../app/api/[...path]/route";

const call = (path: string[], url: string, headers: Record<string, string> = {}) =>
  GET(new NextRequest(url, { headers }), { params: Promise.resolve({ path }) });

afterEach(() => vi.unstubAllGlobals());

function stubApi() {
  const fetchMock = vi.fn(async () => new Response('{"ok":true}', { status: 200, headers: { "content-type": "application/json", "cache-control": "private, no-store" } }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
const sent = (m: ReturnType<typeof stubApi>) => ({ url: String((m.mock.calls[0] as unknown[])[0]), headers: ((m.mock.calls[0] as unknown[])[1] as { headers: Record<string, string> }).headers });

describe("API proxy: private options routes", () => {
  it("forwards the Access token to the API for options/meta and options/result", async () => {
    const m = stubApi();
    const r = await call(["options", "result"], "http://x/api/options/result?strategy=A&period=2020", { "cf-access-jwt-assertion": "tok.en.sig", "cf-connecting-ip": "1.2.3.4" });
    expect(r.status).toBe(200);
    expect(r.headers.get("cache-control")).toBe("private, no-store");
    const s = sent(m);
    expect(s.url).toBe("http://mich-sim-api:8000/api/options/result?strategy=A&period=2020");
    expect(s.headers["cf-access-jwt-assertion"]).toBe("tok.en.sig");
    expect(s.headers["cf-connecting-ip"]).toBe("1.2.3.4");
    const m2 = stubApi();
    await call(["options", "meta"], "http://x/api/options/meta", { "cf-access-jwt-assertion": "t" });
    expect(sent(m2).url).toBe("http://mich-sim-api:8000/api/options/meta?");
  });

  it("sends no token header when the visitor has none (the API then answers 401 itself)", async () => {
    const m = stubApi();
    await call(["options", "meta"], "http://x/api/options/meta");
    expect("cf-access-jwt-assertion" in sent(m).headers).toBe(false);
  });

  it("passes the API's 401 through untouched", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response('{"error":{"code":"unauthorized"}}', { status: 401, headers: { "content-type": "application/json", "cache-control": "no-store" } })));
    const r = await call(["options", "meta"], "http://x/api/options/meta");
    expect(r.status).toBe(401);
    expect((await r.json()).error.code).toBe("unauthorized");
  });

  it("does not open any other options path", async () => {
    const m = stubApi();
    for (const p of [["options"], ["options", "x"], ["options", "meta", "extra"], ["options", ".."], ["options", "result", "..", "meta"], ["x", "meta"]]) {
      expect((await call(p, "http://x/api/" + p.join("/"), { "cf-access-jwt-assertion": "t" })).status).toBe(404);
    }
    expect(m).not.toHaveBeenCalled();
  });
});

describe("API proxy: public routes are unchanged", () => {
  it("never forwards the Access token on public routes", async () => {
    const m = stubApi();
    await call(["backtest"], "http://x/api/backtest?h=AAPL:100", { "cf-access-jwt-assertion": "tok", "cf-connecting-ip": "9.9.9.9" });
    const s = sent(m);
    expect(s.url).toBe("http://mich-sim-api:8000/api/backtest?h=AAPL%3A100");
    expect("cf-access-jwt-assertion" in s.headers).toBe(false);
    expect(s.headers["cf-connecting-ip"]).toBe("9.9.9.9");
  });

  it("still serves exactly the five public names", async () => {
    stubApi();
    for (const n of ["meta", "range", "symbols", "securities", "backtest"]) expect((await call([n], "http://x/api/" + n)).status).toBe(200);
    expect((await call(["result"], "http://x/api/result")).status).toBe(404);
  });
});

describe("API proxy: never cached by Next", () => {
  // Per-user data behind Access must not be prerendered or stored by Next (the container's root filesystem is read-only).
  it("is a dynamic route", () => {
    expect(dynamic).toBe("force-dynamic");
  });

  it("fetches the API with cache: no-store", async () => {
    const m = stubApi();
    await call(["options", "meta"], "http://x/api/options/meta", { "cf-access-jwt-assertion": "t" });
    expect((m.mock.calls[0] as unknown[])[1]).toMatchObject({ cache: "no-store" });
  });
});
