import type { ApiFailure, Meta, RunResult, SecurityInfo } from "./types";

export class ApiException extends Error {
  constructor(public failure: ApiFailure) { super(failure.kind); }
}

async function get<T>(path: string, params?: URLSearchParams | Record<string, string>, signal?: AbortSignal): Promise<T> {
  const qs = params ? "?" + new URLSearchParams(params as Record<string, string>).toString() : "";
  let res: Response;
  try {
    res = await fetch(`/api/${path}${qs}`, { signal, headers: { Accept: "application/json" } });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiException({ kind: "offline" });
  }
  if (res.ok) return (await res.json()) as T;
  let body: { error?: { code?: string; message?: string; field?: string; options?: string[]; retry_after?: number } } = {};
  try { body = await res.json(); } catch { /* not JSON (proxy error page) */ }
  const retry = Number(res.headers.get("retry-after") ?? body.error?.retry_after ?? 30) || 30;
  if (res.status === 429) throw new ApiException({ kind: "rate", retryAfter: retry });
  if (res.status === 503) throw new ApiException({ kind: "busy", retryAfter: retry });
  if (res.status === 504 || body.error?.code === "timeout") throw new ApiException({ kind: "timeout" });
  if (res.status === 422 || res.status === 414) {
    throw new ApiException({ kind: "invalid", message: body.error?.message ?? "That request wasn't valid.", code: body.error?.code ?? "invalid",
      field: body.error?.field, options: body.error?.options });
  }
  throw new ApiException({ kind: "server" });
}

export const getMeta = () => get<Meta>("meta");
export const getRange = (params: Record<string, string>) => get<{ from: string; to: string; sessions: number }>("range", params);
export const searchSymbols = (q: string, signal?: AbortSignal) =>
  get<{ total: number; results: SecurityInfo[] }>("symbols", { q, limit: "25" }, signal);
export const lookup = (ids: string[]) =>
  get<{ results: { query: string; matches: SecurityInfo[] }[] }>("securities", { ids: ids.join(",") });
export const runBacktest = (params: URLSearchParams, signal?: AbortSignal) => get<RunResult>("backtest", params, signal);
