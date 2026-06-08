// Thin API client. All requests send cookies (httpOnly session) via credentials.
const BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}/api${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export type Currency = "USD" | "GBP";
export type SourceType = "plaid" | "csv";

export interface AccountCreate {
  name: string;
  institution: string;
  source_type: SourceType;
  base_currency: string;
}

export interface AccountOut {
  id: number;
  name: string;
  institution: string;
  source_type: SourceType;
  base_currency: string;
  linked: boolean;
}

export interface SyncResult {
  holdings: number;
  transactions: number;
  warnings: string[];
}

export interface ValueSeries {
  base_currency: string;
  series: { date: string; total: number }[];
  warnings: string[];
}

export interface AllocationRow {
  category: string;
  actual_value: number;
  actual_pct: number;
  target_pct: number | null;
  drift_pct: number | null;
}

export interface AllocationResponse {
  dimension: string;
  base_currency: string;
  rows: AllocationRow[];
  warnings: string[];
}

export interface BenchmarkResponse {
  base_currency: string;
  benchmark: { id: number; name: string; symbol: string };
  dates: string[];
  portfolio: number[];
  benchmark_series: number[];
  portfolio_return_pct: number | null;
  benchmark_return_pct: number | null;
  excess_return_pct: number | null;
  caveat: string;
  warnings: string[];
}

export const api = {
  login: (email: string, password: string) =>
    req("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  me: () => req<{ email: string }>("/auth/me"),
  accounts: () => req<AccountOut[]>("/accounts"),
  createAccount: (body: AccountCreate) =>
    req<AccountOut>("/accounts", { method: "POST", body: JSON.stringify(body) }),
  getLinkToken: () =>
    req<{ link_token: string }>("/plaid/link-token", { method: "POST" }),
  exchangeToken: (accountId: number, publicToken: string) =>
    req("/plaid/exchange", {
      method: "POST",
      body: JSON.stringify({ account_id: accountId, public_token: publicToken }),
    }),
  syncPlaid: (accountId: number) =>
    req<SyncResult>(`/imports/plaid/${accountId}/sync`, { method: "POST" }),
  valueOverTime: (base: Currency) =>
    req<ValueSeries>(`/portfolio/value-over-time?base=${base}`),
  allocation: (dimension: string, base: Currency) =>
    req<AllocationResponse>(`/portfolio/allocation?dimension=${dimension}&base=${base}`),
  benchmarks: () => req<any[]>("/config/benchmarks"),
  portfolioVsBenchmark: (benchmarkId: number, base: Currency) =>
    req<BenchmarkResponse>(`/portfolio/benchmark?benchmark_id=${benchmarkId}&base=${base}`),
};
