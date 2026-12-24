import type { OptionsParam } from "./options";
import { OptionsError } from "./options";
import { fd, fdm, usd } from "./format";

/** Private paper trading: the shape of GET /api/options/paper (api/mich_api/paper.py serves the trader's public/state.json,
 *  built in paper/mich_paper/snapshot.py), the client for it and the three commands, and the pure helpers the two pages use. */

export interface PaperPosition {
  symbol: string; kind: "stock" | "option"; right: "call" | "put" | null; strike: number | null; expiry: string | null;
  qty: number; avg_price: number; mark: number | null; value: number | null;
}
export interface PaperFill { ts: string; symbol: string; qty: number; price: number; cash: number; source: string }
export interface PaperNavPoint { date: string; nav: number; spy: number | null; kind?: "start" | "eod" | string }
export type BookStatus = "new" | "running" | "stopping" | "stopped" | string;
export interface PaperBook {
  id: number; code: string; label: string; status: BookStatus; started: string; stopped: string | null;
  allocated: number; cash: number; value: number | null; settings: Record<string, number | boolean>; start_spot: number | null;
  next_run: string | null; stopping_at: string | null;
  positions: PaperPosition[]; nav: PaperNavPoint[]; fills: PaperFill[]; note: string | null;
}
export interface PaperMinimum { label?: string; amount: number | null; reason?: string }
export interface PaperState {
  schema: number; generated_at: string;
  trader: { alive: boolean; age_s: number | null };
  status: { state: "ok" | "out_of_sync" | "needs_reinit"; out_of_sync: boolean; needs_reinit: boolean; since?: string | null;
    new_account?: { number: string | null; cash: number | null }; archives_books?: number };
  unallocated: number;
  minimums: { as_of: string | null; spot: number | null; strategies: Record<string, PaperMinimum | undefined> };
  books: PaperBook[];
  schedule: { next_run: string | null };
}

/** The reply of a command: the trader accepted it (`accepted`), has not answered yet (`pending`), or the API said why not. */
export type CommandResult = { ok: true; pending: boolean } | { ok: false; kind: "signin" | "refused" | "down"; message: string };

const JSON_HEADERS = { Accept: "application/json" };

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    // same handling as /options: a lapsed Access session is answered with a redirect, which comes back as an opaque redirect
    res = await fetch(path, { signal, redirect: "manual", cache: "no-store", headers: JSON_HEADERS });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new OptionsError("offline");
  }
  if (res.type === "opaqueredirect" || res.status === 401) throw new OptionsError("signin");
  if (!res.ok) throw new OptionsError("offline");
  try { return (await res.json()) as T; } catch (e) {
    if (signal?.aborted || (e as Error).name === "AbortError") throw e;
    throw new OptionsError("offline");
  }
}

export const getPaperState = async (signal?: AbortSignal): Promise<PaperState> => {
  const s = await getJson<PaperState>("/api/options/paper", signal);
  // a partial snapshot is the same as no snapshot: the Start block and the page read these keys without checking them again
  const ok = s && typeof s === "object" && Array.isArray(s.books) && s.status && typeof s.status === "object" && typeof s.unallocated === "number"
    && s.trader && typeof s.trader === "object" && s.minimums && typeof s.minimums === "object" && s.minimums.strategies && typeof s.minimums.strategies === "object";
  if (!ok) throw new OptionsError("offline");
  return s;
};

/** `took` = the answers that say the trader took the command. Start and Re-init answer `accepted`; the answer to Stop carries the book's own
 *  status instead (`stopping`, or `stopped` when it had nothing to close), because the API merges the trader's result over its own `status`. */
async function post(path: string, body: unknown, took: string[] = ["accepted"]): Promise<CommandResult> {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", redirect: "manual", cache: "no-store", headers: { ...JSON_HEADERS, "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch { return { ok: false, kind: "down", message: "Could not reach the paper trader" }; }
  if (res.type === "opaqueredirect" || res.status === 401) return { ok: false, kind: "signin", message: "" };
  let data: { status?: string; error?: { message?: string } } = {};
  try { data = await res.json(); } catch { /* not JSON */ }
  // only the API's own answer counts: a 200 from a login page or a proxy is not an accepted command
  if (res.ok && data.status && (took.includes(data.status) || data.status === "pending")) return { ok: true, pending: data.status === "pending" };
  if (res.ok) return { ok: false, kind: "down", message: "Could not reach the paper trader" };
  const message = data.error?.message ?? "";
  if (res.status === 422 || res.status === 409) return { ok: false, kind: "refused", message: message || "Refused" };
  return { ok: false, kind: "down", message: res.status === 403 ? "Not allowed" : message || "Could not reach the paper trader" };
}

/** Start sends the strategy and the amount only: the trader starts it with citronix's defaults, which are the values the backtest
 *  page shows (the page's settings are display strings, not numbers to send back). */
export const startPaper = (strategy: string, amount: number) => post("/api/options/paper/start", { strategy, amount });
export const stopPaper = (book: number) => post("/api/options/paper/stop", { book }, ["accepted", "stopping", "stopped"]);
export const reinitPaper = () => post("/api/options/paper/reinit", { confirm: "reinit" });

// ---- books ---------------------------------------------------------------------------------------------------------
export const isLive = (b: PaperBook): boolean => b.status === "new" || b.status === "running" || b.status === "stopping";

/** Running books, oldest first (the order of the account list and of the page). */
export function liveBooks(s: PaperState): PaperBook[] {
  return s.books.filter(isLive).sort((a, b) => (a.started < b.started ? -1 : a.started > b.started ? 1 : a.id - b.id));
}

/** Element ids: the strategy code, and `CODE-<book id>` for a second book of the same strategy. */
export function anchors(books: PaperBook[]): Map<number, string> {
  const seen = new Set<string>(), out = new Map<number, string>();
  for (const b of books) { out.set(b.id, seen.has(b.code) ? `${b.code}-${b.id}` : b.code); seen.add(b.code); }
  return out;
}

const ETF = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit" });
const ETT = new Intl.DateTimeFormat("en-GB", { timeZone: "America/New_York", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
/** The New York calendar day of an instant, "2026-12-14". A bare date passes through. */
export const etDay = (iso: string): string => {
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso;
  // the trader stamps a row that only has a date as midnight UTC: that is the date itself, not the evening before in New York
  if (iso.endsWith("T00:00:00Z")) return iso.slice(0, 10);
  return ETF.format(new Date(iso));
};
export const etTime = (iso: string): string => ETT.format(new Date(iso));
/** "14 Dec, 16:05 ET", or "16:05 ET" on `today`. */
export function etWhen(iso: string, today: string): string {
  const day = etDay(iso);
  return day === today ? `${etTime(iso)} ET` : `${fdm(day)}, ${etTime(iso)} ET`;
}

/** One line per point, one point per day: the close ("eod") wins over the start row of the same day. Start row = the allocation. */
export function navSeries(b: PaperBook): PaperNavPoint[] {
  const byDay = new Map<string, PaperNavPoint>();
  for (const p of b.nav) {
    const had = byDay.get(p.date);
    if (!had || (had.kind === "start" && p.kind !== "start")) byDay.set(p.date, p);
  }
  return [...byDay.values()].sort((x, y) => (x.date < y.date ? -1 : x.date > y.date ? 1 : 0));
}

export interface BookFigures {
  value: number; ret: number | null; spy: number | null; series: { dates: string[]; nav: number[]; spy: number[] } | null; lastDate: string;
}
/** Value, return and SPY's since the start, and the chart series (SPY scaled to the allocation from the start price). */
export function figures(b: PaperBook): BookFigures {
  const startDay = etDay(b.started);
  const value = b.value ?? b.allocated;
  const pts = b.status === "new" ? [] : navSeries(b).filter((p) => p.spy != null && p.nav != null);
  const base = b.start_spot && b.start_spot > 0 ? b.start_spot : pts.length ? (pts[0].spy as number) : null;
  const marked = b.status !== "new" && pts.length > 0 && base != null;
  const last = pts.length ? pts[pts.length - 1] : null;
  const series = pts.length >= 2 && base != null ? {
    dates: pts.map((p) => p.date), nav: pts.map((p) => p.nav), spy: pts.map((p) => (b.allocated * (p.spy as number)) / base),
  } : null;
  return {
    value, ret: marked ? value / b.allocated - 1 : null, spy: marked && last ? (last.spy as number) / (base as number) - 1 : null,
    series, lastDate: last ? last.date : startDay,
  };
}

// ---- positions and trades ------------------------------------------------------------------------------------------
const OCC = /^([A-Z]{1,6})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/;
export interface Occ { root: string; expiry: string; right: "Call" | "Put"; strike: number }
export function parseOcc(sym: string): Occ | null {
  const m = OCC.exec(sym);
  if (!m) return null;
  return { root: m[1], expiry: `20${m[2]}-${m[3]}-${m[4]}`, right: m[5] === "C" ? "Call" : "Put", strike: Number(m[6]) / 1000 };
}
const strikeText = (k: number) => (Number.isInteger(k) ? String(k) : k.toFixed(2));
export const legName = (o: Occ) => `${o.right} ${strikeText(o.strike)}`;

export const daysTo = (expiry: string, today: string): number => Math.round((Date.parse(expiry + "T00:00:00Z") - Date.parse(today + "T00:00:00Z")) / 864e5);
const dayWord = (n: number) => { const d = Math.max(0, n); return `${d} ${d === 1 ? "day" : "days"}`; };

export interface PositionRow { key: string; name: string; sub: string | null; qty: number | null; value: number | null; cash?: boolean }
/** Shares first, then the option legs by expiry (puts before calls, low strikes first), then Cash. */
export function positionRows(b: PaperBook, today: string): PositionRow[] {
  const shares: PositionRow[] = [], legs: { r: PositionRow; expiry: string; right: string; strike: number }[] = [];
  for (const p of b.positions) {
    let o = p.kind === "option" ? parseOcc(p.symbol) : null;
    if (!o && p.kind === "option" && p.strike != null && p.expiry && (p.right === "call" || p.right === "put")) { // the API's own fields
      o = { root: "", expiry: p.expiry, right: p.right === "call" ? "Call" : "Put", strike: p.strike };
    }
    if (o) {
      legs.push({ expiry: o.expiry, right: o.right, strike: o.strike, r: { key: p.symbol, name: legName(o), sub: `${fd(o.expiry)} \u00b7 ${dayWord(daysTo(o.expiry, today))}`, qty: p.qty, value: p.value } });
    } else if (p.kind === "stock") {
      shares.push({ key: p.symbol, name: p.symbol, sub: p.mark != null ? `$${p.mark.toFixed(2)}` : null, qty: p.qty, value: p.value });
    }
  }
  legs.sort((x, y) => (x.expiry < y.expiry ? -1 : x.expiry > y.expiry ? 1 : x.right === y.right ? x.strike - y.strike : x.right === "Put" ? -1 : 1));
  return [...shares, ...legs.map((l) => l.r), { key: "cash", name: "Cash", sub: null, qty: null, value: b.cash, cash: true }];
}
/** How many positions Stop closes (shares count as one). */
export const openPositions = (b: PaperBook): number => b.positions.filter((p) => p.qty !== 0).length;

export interface TradeRow { key: string; date: string; what: string; sub: string; cash: number }
/** The last trades as rows: the partial fills of one order (same day, instrument, direction and source) are one row. Newest first. */
export function tradeRows(b: PaperBook, limit = 10): TradeRow[] {
  const groups = new Map<string, { date: string; fill: PaperFill; qty: number; cash: number; at: number }>();
  b.fills.forEach((f, i) => {
    const date = etDay(f.ts), key = `${date}|${f.symbol}|${Math.sign(f.qty)}|${f.source}`;
    const g = groups.get(key);
    if (g) { g.qty += f.qty; g.cash += f.cash; } else groups.set(key, { date, fill: f, qty: f.qty, cash: f.cash, at: i });
  });
  return [...groups.values()].sort((a, c) => a.at - c.at).slice(0, limit).map((g, i) => {
    const o = parseOcc(g.fill.symbol), n = Math.abs(g.qty), src = g.fill.source;
    if (!o) {
      return { key: `${i}`, date: g.date, what: `${g.qty > 0 ? "Bought" : "Sold"} ${n.toLocaleString("en-US")} ${g.fill.symbol}`, sub: `$${(Math.abs(g.cash) / n).toFixed(2)}`, cash: g.cash };
    }
    const verb = src === "OPEXP" ? "Expired" : src === "OPASN" ? "Assigned" : src === "OPEXC" ? "Exercised" : g.qty > 0 ? "Bought" : "Sold";
    const px = verb === "Bought" || verb === "Sold" ? `$${(Math.abs(g.cash) / (n * 100)).toFixed(2)}` : "$0";
    return { key: `${i}`, date: g.date, what: `${verb} ${n} ${legName(o)}`, sub: `${fd(o.expiry)} \u00b7 ${px}`, cash: g.cash };
  });
}

// ---- settings snapshot ---------------------------------------------------------------------------------------------
const plural = (n: number, one: string) => `${n} ${n === 1 ? one : one + "s"}`;
const FORMAT: Record<string, (v: number) => string> = {
  target_dte: (v) => plural(v, "day"), entropy_persistence_days: (v) => plural(v, "day"),
  sma_window: (v) => plural(v, "session"), lookback: (v) => plural(v, "session"), refit_interval: (v) => plural(v, "session"),
  min_train_sessions: (v) => plural(v, "session"), entropy_window: (v) => plural(v, "session"), bernoulli_window: (v) => plural(v, "session"),
  signal_lag: (v) => plural(v, "session"), risk_budget_pct: (v) => `${(v * 100).toFixed(1)}% of NAV`,
};
/** The book's settings in the same rows as /options > Settings: labels from the backtest manifest, values from what the book started with. */
export function settingsFacts(settings: Record<string, number | boolean>, params: OptionsParam[]): { key: string; label: string; value: string }[] {
  return params.map((p) => {
    const raw = settings[p.key];
    const value = typeof raw === "number" ? (FORMAT[p.key] ? FORMAT[p.key](raw) : String(raw)) : p.value;
    return { key: p.key, label: p.label, value };
  });
}

// ---- Start ---------------------------------------------------------------------------------------------------------
export type StartView =
  | { kind: "hidden" }
  | { kind: "running"; book: PaperBook }
  | { kind: "paused"; why: "sync" | "reinit" | "trader" | "unavailable" | "room"; min?: number; free?: number }
  | { kind: "open"; min: number; free: number };

/** What the Start block shows for a strategy. `hidden` = leave it out (the paper API is down). */
export function startView(s: PaperState | null, code: string): StartView {
  if (!s) return { kind: "hidden" };
  const book = liveBooks(s).find((b) => b.code === code);
  if (book) return { kind: "running", book };
  if (s.status.needs_reinit) return { kind: "paused", why: "reinit" };
  if (s.status.out_of_sync) return { kind: "paused", why: "sync" };
  if (!s.trader.alive) return { kind: "paused", why: "trader" };
  const min = s.minimums.strategies[code]?.amount;
  if (min == null || !Number.isFinite(min) || min <= 0) return { kind: "paused", why: "unavailable" };
  const free = Math.floor(s.unallocated);
  if (Math.ceil(min) > free) return { kind: "paused", why: "room", min: Math.ceil(min), free };
  return { kind: "open", min: bounds(min, free).min, free };
}

/** The floor of the amount: the minimum rounded up to the next $100 (the default), or to the next dollar when the $100 step would not fit the free cash. */
export function bounds(min: number, free: number): { min: number; free: number } {
  const up = Math.ceil(min / 100) * 100;
  return { min: up <= free ? up : Math.ceil(min), free };
}

/** Digits only, no leading zeros, capped so a paste cannot overflow. "" stays "". */
export const cleanAmount = (raw: string): string => raw.split(".")[0].replace(/\D/g, "").replace(/^0+/, "").slice(0, 10);
export const amountText = (digits: string): string => (digits ? Number(digits).toLocaleString("en-US") : "");
export const amountValue = (digits: string): number => (digits ? Number(digits) : 0);
export const startLabel = (amount: number): string => `Start with ${usd(amount)}`;
