import type { OptionsResult } from "./options";
import type { Sym } from "./symbols";

/** The strategy composer (private, /options/compose): the spec the API validates (docs/composer-spec.md, version 2), the shapes of
 *  /api/options/{templates,preview,run,strategies}, and their client. The draft on the page IS a spec, so nothing is translated on
 *  the way to the API. The words and the pure editing rules live in compose-draft.ts. */

export type Side = "buy" | "sell";
export type Kind = "put" | "call";
export type Strike = { pct_of_spot: number; snap?: "nearest" | "down" | "up" } | { delta: number };
export type Qty = { per_100_shares: number } | { risk_budget_pct: number };
export type Exit = { type: "expiry" } | { type: "close_at_dte"; dte: number } | { type: "take_profit_pct"; pct: number } | { type: "stop_loss_pct"; pct: number };
export interface Leg { side: Side; type: Kind; strike: Strike; qty: Qty; exit?: Exit }
export interface When { vs_sma?: { side: "above" | "below"; days: number }; iv?: { side: "above" | "below"; pct: number } }
export interface Spec {
  version: 2; name?: string; underlying?: Sym; core: { pct: number }; dte: number; legs: Leg[]; when: When;
  execution?: { slippage: number; no_quote: string };
}

export interface Template { id: string; label: string; description: string; builtin: string | null; verified: boolean; spec: Spec }
export interface Limits {
  max_legs: number; max_saved: number; date_min: string; date_max: string; min_range_days: number; name_max: number; dte: [number, number];
  per_100_shares: [number, number]; risk_budget_pct: [number, number]; sma_days: [number, number]; iv_pct: [number, number];
}
export interface Fact { leg: number | null; text: string; blocking: boolean }
export interface PreviewLeg { leg: number; side: Side; type: Kind; strike: number; strike_pct: number; premium: number; premium_pct: number; delta: number }
export interface Preview {
  spec: Spec; spec_hash: string; sentence: string; code_line: string; underlying?: Sym; spot: number | null; spot_as_of: string | null;
  /** P&L as a fraction of capital at expiry for a move of the index of -30%..+30% in 0.5% steps (121 points) */
  curve: { move: number; pnl: number }[];
  legs: PreviewLeg[];
  min_capital: { amount: number | null; reason?: string; spot?: number };
  facts: Fact[];
}
/** A preview the API refused: the problems as facts (all blocking), the first one as a plain message. */
export interface Refused { message: string; facts: Fact[] }

export type RunStatus = "queued" | "running" | "done" | "failed";
export interface Job { id: string; status: RunStatus; ahead: number | null; started_at: string | null; error: string | null; cached?: boolean; from?: string; to?: string; result?: OptionsResult }

/** A saved strategy as GET /api/options/strategies lists it. */
export interface Saved {
  id: string; key: string; name: string; spec: Spec; spec_hash: string; code_line: string; sentence: string; created: string;
  runs: Record<string, { status: string; cagr: number | null; max_dd: number | null; error: string | null }>;
}

export class ComposeError extends Error {
  constructor(public kind: "signin" | "offline" | "refused", public message: string, public status = 0, public code = "", public facts: Fact[] = []) { super(message); }
}

type Body = { method: "GET" } | { method: "POST"; body: unknown } | { method: "DELETE" };

async function call<T>(path: string, init: Body, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    // "manual": a lapsed Access session is answered with a redirect to the login host, which a script cannot follow (CORS): it comes back opaque
    res = await fetch(path, {
      method: init.method, signal, redirect: "manual", cache: "no-store",
      headers: init.method === "POST" ? { Accept: "application/json", "Content-Type": "application/json" } : { Accept: "application/json" },
      body: init.method === "POST" ? JSON.stringify(init.body) : undefined,
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ComposeError("offline", "Could not reach MICH");
  }
  if (res.type === "opaqueredirect" || res.status === 401) throw new ComposeError("signin", "");
  let data: unknown = null;
  try { data = await res.json(); } catch (e) {
    if (signal?.aborted || (e as Error).name === "AbortError") throw e; // cancelled while the body was arriving: not a failure
  }
  if (!res.ok) {
    const err = (data as { error?: { code?: string; message?: string; facts?: Fact[] } } | null)?.error;
    if (res.status === 422 || res.status === 409 || res.status === 429 || res.status === 404) throw new ComposeError("refused", err?.message ?? "Refused", res.status, err?.code ?? "", err?.facts ?? []);
    throw new ComposeError("offline", err?.message ?? "Could not reach MICH", res.status, err?.code ?? "");
  }
  if (data == null || typeof data !== "object") throw new ComposeError("offline", "Could not reach MICH");
  return data as T;
}

export const getTemplates = (signal?: AbortSignal) => call<{ templates: Template[]; limits: Limits }>("/api/options/templates", { method: "GET" }, signal);
export const getSaved = (signal?: AbortSignal) => call<{ strategies: Saved[]; limits: Limits }>("/api/options/strategies", { method: "GET" }, signal);

/** The preview of a spec. A spec the API refuses comes back as `{ refused }` (a normal answer: the page shows it as facts), anything else throws. */
export async function previewSpec(spec: Spec, signal?: AbortSignal): Promise<{ preview: Preview } | { refused: Refused }> {
  try {
    return { preview: await call<Preview>("/api/options/preview", { method: "POST", body: { spec } }, signal) };
  } catch (e) {
    if (e instanceof ComposeError && e.kind === "refused" && e.status === 422 && e.code === "invalid_spec") return { refused: { message: e.message, facts: e.facts } };
    throw e;
  }
}

/** Starts a backtest. `strategy` (a saved id) or `spec`, over from..to. */
export const startRun = (what: { spec: Spec } | { strategy: string }, from: string, to: string) =>
  call<Job>("/api/options/run", { method: "POST", body: { ...what, from, to } });
export const getRun = (id: string, signal?: AbortSignal) => call<Job>(`/api/options/run/${id}`, { method: "GET" }, signal);

/** Create (no id) or overwrite (id) a saved strategy. */
export const saveStrategy = (spec: Spec, name: string, id?: string) =>
  call<Saved>("/api/options/strategies", { method: "POST", body: { ...(id ? { id } : {}), name, spec } });
export const deleteStrategy = (id: string) => call<{ deleted: string }>(`/api/options/strategies/${id}`, { method: "DELETE" });

const sleep = (ms: number, signal: AbortSignal) => new Promise<void>((resolve, reject) => {
  if (signal.aborted) return reject(new DOMException("aborted", "AbortError"));
  const t = setTimeout(resolve, ms);
  signal.addEventListener("abort", () => { clearTimeout(t); reject(new DOMException("aborted", "AbortError")); }, { once: true });
});

/** Follows a run to its end, asking once a second. `onJob` sees every answer (queue position, running). A job the worker has forgotten
 *  (404) or five answers in a row that fail end it with an error; a single hiccup does not. Resolves with the finished job (`failed` included). */
export async function pollRun(first: Job, signal: AbortSignal, onJob: (j: Job) => void = () => {}, everyMs = 1000): Promise<Job> {
  let job = first, misses = 0;
  onJob(job);
  while (job.status === "queued" || job.status === "running" || (job.status === "done" && !job.result)) {
    if (!(job.status === "done")) await sleep(everyMs, signal);
    try { job = await getRun(job.id, signal); misses = 0; } catch (e) {
      if ((e as Error).name === "AbortError") throw e;
      if ((e instanceof ComposeError && e.status === 404) || ++misses >= 5) throw e;
      continue;
    }
    onJob(job);
  }
  return job;
}

/** A finished backtest's result, or an error: start it, wait for it. For the overlay, which has no use for the progress. */
export async function runToResult(what: { spec: Spec } | { strategy: string }, from: string, to: string, signal: AbortSignal): Promise<OptionsResult> {
  const job = await pollRun(await startRun(what, from, to), signal);
  if (job.status !== "done" || !job.result) throw new ComposeError("refused", job.error ?? "the run failed");
  return job.result;
}
