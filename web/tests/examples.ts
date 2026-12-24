/** Helpers for the shared API examples (`api-examples/` at the repo root, checked by the API's tests too; `api-examples/README.md`). */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { expect, vi } from "vitest";

/** TypeScript widens every literal it reads from a .json file (`"buy"` becomes `string`, `[1, 2]` becomes `number[]`). This is what a type
 *  `T` looks like after that, so `fits<T>(json)` can check the whole shape (every key `T` requires, every value's kind, nulls, arrays)
 *  at compile time; only which string a union allows is left to the tests that read it. */
export type Wide<T> = T extends string ? string : T extends number ? number : T extends boolean ? boolean
  : T extends readonly (infer U)[] ? Wide<U>[] : T extends object ? { [K in keyof T]: Wide<T[K]> } : T;

/** An example's body as the page's type `T`. It does not compile when the example lacks something `T` requires or has another kind of value there:
 *  that is the check that the type fits the API. (The one cast is here, after the check, because of the widening above.) */
export function fits<T>(body: Wide<T>): T {
  return body as unknown as T;
}

/** The file's shape: how it was asked (`GET /api/options/meta`), what was sent (POST), the status and the body. */
export interface Example { request: string; sent?: unknown; status: number; body: unknown }

const ROOT = new URL("../../api-examples/", import.meta.url).pathname;

/** Every example file, by name (`options/meta`), read from the folder. For tests that go over all of them. */
export function allExamples(): Record<string, Example> {
  const out: Record<string, Example> = {};
  const walk = (dir: string) => {
    for (const n of readdirSync(dir).sort()) {
      const p = join(dir, n);
      if (statSync(p).isDirectory()) walk(p);
      else if (n.endsWith(".json")) out[relative(ROOT, p).replace(/\.json$/, "")] = JSON.parse(readFileSync(p, "utf8"));
    }
  };
  walk(ROOT);
  return out;
}

/** Answer the next fetch the way the API did in the example, run the client, and check the client asked the way the example says it was asked
 *  (the method, the address and the JSON it sent). */
export async function replay<R>(ex: Example, run: () => Promise<R>, opts: { type?: ResponseType } = {}): Promise<R> {
  const f = vi.fn(async () => ({ status: ex.status, ok: ex.status >= 200 && ex.status < 300, type: opts.type ?? "basic", json: async () => ex.body }));
  vi.stubGlobal("fetch", f);
  const result = await run();
  expect(f).toHaveBeenCalledTimes(1);
  const [method, path] = ex.request.split(" ");
  const [url, init] = f.mock.calls[0] as unknown as [string, { method?: string; body?: string }];
  expect(url).toBe(path);
  expect(init.method ?? "GET").toBe(method);
  if (ex.sent !== undefined) expect(JSON.parse(init.body as string)).toEqual(ex.sent);
  else expect(init.body).toBeUndefined();
  return result;
}
