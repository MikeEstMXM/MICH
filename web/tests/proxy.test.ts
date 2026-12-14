import { afterEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { GET, POST, dynamic } from "../app/api/[...path]/route";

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

const post = (path: string[], body: string, headers: Record<string, string> = { "content-type": "application/json" }) =>
  POST(new NextRequest("http://mich.example/api/" + path.join("/"), { method: "POST", body, headers }), { params: Promise.resolve({ path }) });

describe("API proxy: paper trading", () => {
  it("GET options/paper forwards the Access token like the other private reads", async () => {
    const m = stubApi();
    await call(["options", "paper"], "http://x/api/options/paper", { "cf-access-jwt-assertion": "tok" });
    expect(sent(m).url).toBe("http://mich-sim-api:8000/api/options/paper?");
    expect(sent(m).headers["cf-access-jwt-assertion"]).toBe("tok");
  });
  it("POSTs only the three paper commands, with the token and the JSON body", async () => {
    for (const c of ["start", "stop", "reinit"]) {
      const m = stubApi();
      const r = await post(["options", "paper", c], '{"x":1}', { "content-type": "application/json; charset=utf-8", "cf-access-jwt-assertion": "tok", "cf-connecting-ip": "1.2.3.4", origin: "http://mich.example", host: "mich.example" });
      expect(r.status).toBe(200);
      const init = (m.mock.calls[0] as unknown as [string, { method: string; body: string; headers: Record<string, string> }])[1];
      expect(String((m.mock.calls[0] as unknown[])[0])).toBe(`http://mich-sim-api:8000/api/options/paper/${c}`);
      expect(init.method).toBe("POST");
      expect(init.body).toBe('{"x":1}');
      expect(init.headers["cf-access-jwt-assertion"]).toBe("tok");
      expect(init.headers["content-type"]).toBe("application/json");
      expect("origin" in init.headers).toBe(false);
    }
  });
  it("refuses every other POST without calling the API", async () => {
    const m = stubApi();
    for (const p of [["backtest"], ["options", "meta"], ["options", "result"], ["options", "paper"], ["options", "paper", "x"], ["options", "paper", "start", "x"], ["options", "paper", ".."]]) {
      expect((await post(p, "{}")).status).toBe(404);
    }
    expect(m).not.toHaveBeenCalled();
  });
  it("refuses anything but JSON (a cross-site form cannot send it), another origin, a cross-site fetch, and big bodies", async () => {
    const m = stubApi();
    expect((await post(["options", "paper", "stop"], "book=1", { "content-type": "application/x-www-form-urlencoded" })).status).toBe(415);
    expect((await post(["options", "paper", "stop"], "{}", { "content-type": "text/plain" })).status).toBe(415);
    expect((await post(["options", "paper", "stop"], "{}", { "content-type": "application/json", origin: "https://evil.example", host: "mich.example" })).status).toBe(403);
    expect((await post(["options", "paper", "stop"], "{}", { "content-type": "application/json", origin: "null", host: "mich.example" })).status).toBe(403);
    expect((await post(["options", "paper", "stop"], "{}", { "content-type": "application/json", "sec-fetch-site": "cross-site" })).status).toBe(403);
    expect((await post(["options", "paper", "stop"], "x".repeat(5000))).status).toBe(413);
    expect(m).not.toHaveBeenCalled();
    expect((await post(["options", "paper", "stop"], "{}", { "content-type": "application/json", origin: "http://mich.example", host: "mich.example" })).status).toBe(200);
  });
  it("passes the API's answers through (422 refusal, 401) and turns an unreachable API into 502", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response('{"error":{"code":"refused"}}', { status: 422, headers: { "content-type": "application/json" } })));
    expect((await post(["options", "paper", "start"], "{}")).status).toBe(422);
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 401 })));
    expect((await post(["options", "paper", "start"], "{}")).status).toBe(401);
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("down"); }));
    expect((await post(["options", "paper", "start"], "{}")).status).toBe(502);
  });
});
