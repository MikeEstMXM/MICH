import type { Stats } from "./types";

/** The private options section: shapes served by /api/options/meta and /api/options/result (see api/mich_api/options.py),
 *  the client for them, and the small pure helpers the page uses. */

export interface OptionsParam { key: string; label: string; value: string; group?: string }
/** `mine`, `underlying`, `code_line` and `runs` are only on saved strategies (the composer): `underlying` is their index (the built-ins are all SPY), `runs` is each standard period's state (pending, queued, running, done, failed). */
export interface OptionsStrategy { key: string; label: string; description: string; params: OptionsParam[]; mine?: boolean; underlying?: string; code_line?: string; created?: string; spec_hash?: string; runs?: Record<string, string> }
export interface OptionsPeriod { id: string; label: string; from: string; to: string; sessions: number }
export interface OptionsMeta {
  generated_at: string; source_commit: string; amount: number;
  benchmark: { key: string; label: string };
  strategies: OptionsStrategy[]; periods: OptionsPeriod[];
  /** period id -> strategy key (or the benchmark key) -> headline numbers, for the picker */
  summary: Record<string, Record<string, { cagr: number; max_dd: number } | undefined>>;
  results: { strategy: string; period: string }[];
  /** index -> period id -> strategy key (or the benchmark key) -> headline numbers over that index's window of the period (QQQ: 2012 on): the strategies on an index whose data
   *  starts earlier (every SPY one) re-run over this one's span, so the picker on this index's pages is like for like. A run not done yet has no entry. */
  matched?: Record<string, Record<string, Record<string, { cagr: number; max_dd: number } | undefined>>>;
  /** how many window-matched runs are still going: the page asks for the meta again while this is above 0 */
  matched_pending?: number;
  /** the composer's state: `enabled` = saved strategies and runs are configured; `date_min`/`date_max` = the dates the data covers */
  composer?: { enabled: boolean; worker_up: boolean; date_min: string; date_max: string; symbols?: Record<string, { available: boolean; date_min: string | null; date_max: string | null }> };
}
export interface OptionsResult {
  strategy: { key: string; label: string };
  benchmark: { key: string; label: string };
  period: { id: string; label: string };
  amount: number;
  range: { from: string; to: string; sessions: number };
  series: { dates: string[]; portfolio: number[]; benchmark: number[]; drawdown: number[]; benchmark_drawdown: number[] };
  stats: { portfolio: Stats; benchmark: Stats };
}
export interface Selection { s: string; p: string }

/** Why a fetch failed: `signin` = the Access session is gone (401, or Access answered with a redirect), `offline` = anything else. */
export class OptionsError extends Error {
  constructor(public kind: "signin" | "offline") { super(kind); }
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    // "manual": a lapsed Access session is answered with a redirect to the login host, which a script cannot follow (CORS). It comes back as an opaque redirect.
    res = await fetch(path, { signal, redirect: "manual", headers: { Accept: "application/json" } });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new OptionsError("offline");
  }
  if (res.type === "opaqueredirect" || res.status === 401) throw new OptionsError("signin");
  if (!res.ok) throw new OptionsError("offline");
  try { return (await res.json()) as T; } catch (e) {
    if (signal?.aborted || (e as Error).name === "AbortError") throw e; // cancelled while the body was still arriving: not a failure
    throw new OptionsError("offline");
  }
}

export const getOptionsMeta = (signal?: AbortSignal) => getJson<OptionsMeta>("/api/options/meta", signal);
export const getOptionsResult = (sel: Selection, signal?: AbortSignal) =>
  getJson<OptionsResult>(`/api/options/result?${new URLSearchParams({ strategy: sel.s, period: sel.p }).toString()}`, signal);

/** Saved strategies, newest first (the picker's Mine group); the built-ins in manifest order. */
export const mineOf = (meta: OptionsMeta): OptionsStrategy[] => meta.strategies.filter((s) => s.mine).sort((a, b) => ((b.created ?? "") < (a.created ?? "") ? -1 : (b.created ?? "") > (a.created ?? "") ? 1 : 0));
export const builtinsOf = (meta: OptionsMeta): OptionsStrategy[] => meta.strategies.filter((s) => !s.mine);

export const hasResult = (meta: OptionsMeta, s: string, p: string): boolean => meta.results.some((r) => r.strategy === s && r.period === p);

/** "2010-2023" -> "2010\u201323", "2020" -> "2020": the labels on the period switch. */
export const shortPeriod = (id: string): string => {
  const m = /^(\d{4})-(\d{4})$/.exec(id);
  return m ? `${m[1]}\u2013${m[2].slice(2)}` : id;
};

/** The view to open: the link's pick, else the last saved pick, else the first strategy over the full span. Each part is kept only
 *  if it exists in the manifest, and the pair only if there is a result for it. */
export function resolveSelection(meta: OptionsMeta, link: { s?: string | null; p?: string | null }, saved: { s?: unknown; p?: unknown } | null): Selection {
  const strategies = meta.strategies.map((x) => x.key), periods = meta.periods.map((x) => x.id);
  const pickS = (v: unknown) => (typeof v === "string" && strategies.includes(v) ? v : null);
  const pickP = (v: unknown) => (typeof v === "string" && periods.includes(v) ? v : null);
  const s = pickS(link.s) ?? pickS(saved?.s) ?? strategies[0];
  const wanted = pickP(link.p) ?? pickP(saved?.p) ?? (periods.includes("2010-2023") ? "2010-2023" : periods[0]);
  const p = hasResult(meta, s, wanted) ? wanted : periods.find((id) => hasResult(meta, s, id)) ?? wanted;
  return { s, p };
}

/** Picking a strategy keeps the period; if that strategy has no result for it, the nearest period it does have. */
export function pickStrategy(meta: OptionsMeta, sel: Selection, s: string): Selection {
  if (hasResult(meta, s, sel.p)) return { s, p: sel.p };
  return { s, p: meta.periods.map((x) => x.id).find((id) => hasResult(meta, s, id)) ?? sel.p };
}

/** The benchmark's symbol for the page's words ("SPY", "QQQ"): a result's benchmark is buy and hold of the strategy's own symbol, key `<SYMBOL>_BUY_HOLD`. */
export function benchName(result: { benchmark: { key: string } }): string {
  const m = /^([A-Z]{1,6})_BUY_HOLD$/.exec(result.benchmark.key);
  return m ? m[1] : "SPY";
}
