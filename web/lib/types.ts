/** Shapes returned by the MICH Sim API (api/mich_api). Dates are ISO strings (YYYY-MM-DD). */

export type Fill = "open" | "close";
export const PERIODS = ["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "Max"] as const;
export type Period = (typeof PERIODS)[number];

export interface ParamSpec {
  name: string; label: string; kind: "choice" | "int" | "float"; default: string | number;
  choices?: { value: string; label: string }[]; min?: number; max?: number; help?: string;
}
export interface StrategySpec { key: string; label: string; description: string; allows_close_fill: boolean; params: ParamSpec[] }

export interface Meta {
  first_session: string; last_session: string; sessions: number; securities: number; data_version: string;
  periods: string[];
  limits: { max_holdings: number; min_amount: number; max_amount: number; max_bps: number; compute_timeout_s: number };
  defaults: { amount: number; strategy: string; benchmark: string; fee_bps: number; slippage_bps: number; fill: Fill; period: Period };
  strategies: StrategySpec[];
  indexes?: { id: string; label: string; as_of?: string; through?: string }[];
}

export interface SecurityInfo {
  id: string; symbol: string; name: string | null; type: string | null; first_trade: string; last_trade: string;
  delisted: boolean; delist_date: string | null; successor_symbol: string | null; lives: number; data_gaps: number;
  bad_prices?: boolean;
  /** index id -> inclusive member ranges [from, to|null], to = null while still a member */
  indexes?: Record<string, [string, string | null][]>;
}

export interface DrawdownInfo {
  depth: number; peak_date: string; trough_date: string; recovery_date: string | null;
  sessions_to_trough: number; sessions_to_recovery: number | null;
}
export interface Stats {
  end_value: number; total_return: number; cagr: number | null; years: number; volatility: number | null;
  sharpe: number | null; max_drawdown: DrawdownInfo;
}
export interface HoldingResult {
  id: string; symbol: string; name: string | null; weight: number; end_value: number; pnl: number; return: number | null;
  contribution_pp: number; fees: number; delisted: boolean; last_trade: string | null; delist_date: string | null;
  first_trade: string; starts_later: boolean;
  /** only when the run was limited to an index: sessions of the run in which it was a member */
  index_sessions?: number;
}
export interface RunEvent {
  kind: "delisting" | "data_gap" | "late_start" | "order_rejected" | "orders_unfilled";
  date: string; id: string | null; symbol: string | null; name: string | null;
  [k: string]: unknown;
}
export interface RunResult {
  params: { from: string; to: string; amount: number; strategy: { key: string; params: Record<string, string> };
    benchmark: string; fee_bps: number; slippage_bps: number; fill: Fill; universe?: string | null; holdings: { id: string; symbol: string; weight: number }[] };
  range: { from: string; to: string; sessions: number };
  series: { dates: string[]; portfolio: number[]; benchmark: number[]; drawdown: number[]; benchmark_drawdown: number[] };
  stats: { portfolio: Stats; benchmark: Stats };
  benchmark: { id: string; symbol: string; name: string | null };
  holdings: HoldingResult[];
  events: RunEvent[]; benchmark_events: RunEvent[];
  costs: { fees_paid: number; traded: number; trades: number };
  assumptions: string[];
  meta: { data_version: string; last_session: string; elapsed_ms: number };
}

/** What the builder holds for one line of the portfolio. */
export interface Holding {
  id: string; symbol: string; name: string | null; weight: number;
  first_trade?: string; last_trade?: string; delisted?: boolean; delist_date?: string | null;
  successor_symbol?: string | null; lives?: number; problem?: string; // problem: shown in error tint, blocks Run
}

export interface Form {
  holdings: Holding[]; amount: number; period: Period | "Custom"; from: string; to: string; sessions: number;
  strategy: string; sparams: Record<string, string>; bench: { id: string; symbol: string; name: string | null };
  fee: number; slip: number; fill: Fill;
}

export type ApiFailure =
  | { kind: "rate"; retryAfter: number }
  | { kind: "timeout" } | { kind: "busy"; retryAfter: number } | { kind: "offline" }
  | { kind: "invalid"; message: string; code: string; field?: string; options?: string[] }
  | { kind: "server" };

/** A third line on the composer's result: another strategy over the same sessions, drawn dashed (`label` names it). */
export interface Overlay { label: string; portfolio: number[]; drawdown: number[]; stats: Stats }
