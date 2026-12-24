import { MINUS } from "./format";

/** The futures sentiment page (/options/sentiment): the shape /api/options/sentiment serves (api/mich_api/sentiment.py), the client for it,
 *  and every rule the page follows that is not markup: where each market sits, search, the number and date formats, the chart's
 *  averages and ticks. Spec: design/sentiment/spec.md. */

export type Trend = "up" | "flat" | "down";
export interface Positioning { side: string; net_pct: number; percentile: number | null; change_pts: number | null; report_date: string; participant: string }
export interface Market {
  symbol: string; name: string; group: string; subgroup: string; etf: string | null; main: string | null; headline: boolean; last_date: string;
  moves: { d1: number | null; d5: number | null; d21: number | null }; trend: Trend | null; positioning: Positioning | null;
  chart: { dates: string[]; close: number[] };
}
export type LeanState = "risk" | "safety" | "mixed" | "unavailable";
export interface Sentiment {
  as_of: string; positioning_as_of: string | null; version: string; groups: string[]; headline: { symbol: string; group: string }[];
  summary: { state: LeanState; lean: number | null; inputs: Record<string, Trend | null> };
  markets: Market[];
}

/** Why a fetch failed: signed out, no data yet (the API's own 503 for it), or anything else. */
export class SentimentError extends Error {
  constructor(public kind: "signin" | "nodata" | "offline") { super(kind); }
}

export async function getSentiment(signal?: AbortSignal): Promise<Sentiment> {
  let res: Response;
  try {
    // "manual": a lapsed Access session is answered with a redirect to the login host, which a script cannot follow (CORS).
    res = await fetch("/api/options/sentiment", { signal, redirect: "manual", headers: { Accept: "application/json" } });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new SentimentError("offline");
  }
  if (res.type === "opaqueredirect" || res.status === 401) throw new SentimentError("signin");
  let body: unknown;
  try { body = await res.json(); } catch (e) {
    if (signal?.aborted || (e as Error).name === "AbortError") throw e;
    throw new SentimentError("offline");
  }
  if (res.status === 503 && (body as { error?: { code?: string } })?.error?.code === "sentiment_unavailable") throw new SentimentError("nodata");
  if (!res.ok || !Array.isArray((body as Sentiment)?.markets)) throw new SentimentError("offline");
  return body as Sentiment;
}

// ---------- words and formats ----------
/** The page title is fixed: it never states a verdict. The marker under it shows the lean (absent when there is no reading). */
export const HEADING = "Market futures";
/** The nine markets that make the reading, as the short names the page uses (plan: Risk = stocks + copper, Safety = Treasuries + gold + dollar). */
export const SHORT: Record<string, string> = { ES: "S&P 500", NQ: "Nasdaq-100", YM: "Dow", RTY: "Russell 2000", HG: "Copper", ZN: "10-year", US: "30-year", GC: "Gold", DX: "Dollar" };
export const WHY: { label: string; symbols: string[] }[] = [
  { label: "Risk", symbols: ["ES", "NQ", "YM", "RTY", "HG"] },
  { label: "Safety", symbols: ["ZN", "US", "GC", "DX"] },
];
export const TREND_ICON = { up: "arrow-up-right", down: "arrow-down-right", flat: "arrow-right" } as const;
/** A lookup that only answers for the table's own keys (a group called "constructor" must not find Object's). */
const own = <T,>(table: Record<string, T>, key: string): T | undefined => (Object.hasOwn(table, key) ? table[key] : undefined);
const NOUN: Record<string, string> = { Stocks: "stocks", Bonds: "bonds", Commodities: "commodities", Others: "markets" };
export const noun = (group: string) => own(NOUN, group) ?? "markets";
const SUBS: Record<string, string[]> = {
  Stocks: ["US indexes", "US sectors", "World indexes"], Bonds: ["US Treasuries", "Short-term rates", "World bonds"],
  Commodities: ["Energy", "Metals", "Grains", "Softs", "Livestock", "Dairy", "Other"], Others: ["Currencies", "Crypto", "Volatility", "Unidentified"],
};
const SUB_LABEL: Record<string, string> = { Unidentified: "Other" };
export const subLabel = (s: string) => own(SUB_LABEL, s) ?? s;
const WHO: Record<string, string> = { "Asset Manager": "Asset managers", "Leveraged Funds": "Leveraged funds", "Managed Money": "Managed money" };
export const who = (participant: string) => own(WHO, participant) ?? participant;
/** Rising volatility is fear, so VIX-like markets swap the two colours (the arrow still points the way it moved). */
export const isVolatility = (m: Market) => m.subgroup === "Volatility";

const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const parts = (iso: string) => { const [y, m, d] = iso.split("-").map(Number); return { y, m: m - 1, d }; };
/** "23 Dec", or "23 Dec 2026" with the year. */
export const day = (iso: string, year = false) => { const t = parts(iso); return `${t.d} ${MON[t.m]}${year ? " " + t.y : ""}`; };
/** A date inside the page's own year has none; another year keeps it. */
export const dayIn = (iso: string, asOf: string) => day(iso, parts(iso).y !== parts(asOf).y);
export const minus = (s: string) => s.replace("-", MINUS);
/** A move in percent (the API sends 0.786 for +0.8%): one decimal, real minus, no sign on zero. */
export function move(v: number | null): string {
  if (v == null) return "\u2014";
  const s = Math.abs(v).toFixed(1);
  return s === "0.0" ? "0.0%" : (v < 0 ? MINUS : "+") + s + "%";
}
export const points = (v: number) => { const s = Math.abs(v).toFixed(1); return (s === "0.0" ? "" : v < 0 ? MINUS : "+") + s + " pts"; };
export function ordinal(p: number): string {
  const n = Math.min(99, Math.max(1, Math.round(p)));
  const t = n % 100;
  return n + (t >= 11 && t <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] ?? "th");
}
/** `long 48%` (whole percent on a row; one decimal under 1% and in the facts). */
export function funds(p: Positioning, exact = false): string {
  const a = Math.abs(p.net_pct);
  return `${p.side} ${exact || a < 1 ? a.toFixed(1) : String(Math.round(a))}%`;
}
export const strip = (percentile: number) => Math.min(99, Math.max(1, percentile));
/** Position of the lean marker on the track, in percent: lean -2 .. +2. */
export const leanAt = (lean: number) => Math.min(100, Math.max(0, ((lean + 2) / 4) * 100));
export const leanLabel = (lean: number) => { const t = lean.toFixed(2); return `Lean ${t === "-0.00" ? "0.00" : minus(t)}, on a scale from \u22122 (safety) to +2 (risk)`; };

/** Phone line two: `ETF`, `CODE`, and `last 6 Feb` for a market whose last session is not the page's date (the parts; the page joins them with the separator dot).
 *  A code with no known name shows only itself, and no ETF. */
export function subParts(m: Market, asOf: string): string[] {
  const bits: (string | null)[] = m.name === m.symbol ? [] : [m.etf, m.symbol];
  if (m.last_date !== asOf) bits.push(`last ${dayIn(m.last_date, asOf)}`);
  return bits.filter((b): b is string => !!b);
}
/** The code and the `last` note that follow the name on desktop. */
export function codeParts(m: Market, asOf: string): string[] {
  return [m.name !== m.symbol ? m.symbol : null, m.last_date !== asOf ? `last ${dayIn(m.last_date, asOf)}` : null].filter((b): b is string => !!b);
}
export function rowLabel(m: Market): string {
  const p = m.positioning;
  return `${m.name}, ${m.trend ? `trend ${m.trend}` : "no trend"}, day ${move(m.moves.d1)}, week ${move(m.moves.d5)}, month ${move(m.moves.d21)}`
    + (p ? `, funds ${funds(p)}${p.percentile != null ? `, ${ordinal(p.percentile)} percentile of 3 years` : ""}` : "");
}

// ---------- where each market sits ----------
export interface GroupView {
  name: string; noun: string; head: Market[]; subs: { name: string; label: string; rows: Market[] }[]; more: number;
  tally: { up: number; flat: number; down: number };
}
export interface Layout {
  groups: GroupView[]; by: Map<string, Market>;
  /** a smaller or duplicate listing sits under its main market: main symbol -> its listings, in the data's order */
  kids: Map<string, Market[]>;
  /** the symbol whose row holds this market: its own, or its main market's */
  home(symbol: string): string;
}

/** The main market a listing belongs under, following main-of-main links; null when it has none present, or the links loop (it then keeps its own row). */
function rootOf(m: Market, by: Map<string, Market>, headline: Set<string>): string | null {
  if (!m.main || headline.has(m.symbol)) return null;
  const seen = new Set([m.symbol]);
  let cur = by.get(m.main);
  while (cur) {
    if (seen.has(cur.symbol)) return null;
    seen.add(cur.symbol);
    const up = cur.main && !headline.has(cur.symbol) ? by.get(cur.main) : undefined;
    if (!up) return cur.symbol;
    cur = up;
  }
  return null;
}

/** Every market is a row (headline first, then "N more" by subgroup) or sits in its main market's "Also listed". Nothing is filtered out. */
export function layout(doc: Sentiment): Layout {
  const by = new Map(doc.markets.map((m) => [m.symbol, m]));
  const heads = doc.headline.filter((h, i) => doc.headline.findIndex((x) => x.symbol === h.symbol) === i);   // a symbol listed twice keeps its first place
  const headline = new Set(heads.map((h) => h.symbol));
  const root = new Map<string, string>();
  const kids = new Map<string, Market[]>();
  for (const m of doc.markets) {
    const r = rootOf(m, by, headline);
    if (!r) continue;
    root.set(m.symbol, r);
    kids.set(r, [...(kids.get(r) ?? []), m]);
  }
  const names = [...doc.groups];
  for (const g of [...heads.map((h) => h.group), ...doc.markets.map((m) => m.group)]) if (!names.includes(g)) names.push(g);
  const groups = names.map((name): GroupView => {
    const head = heads.filter((h) => h.group === name).map((h) => by.get(h.symbol)).filter((m): m is Market => !!m);
    const rest = doc.markets.filter((m) => m.group === name && !root.has(m.symbol) && !headline.has(m.symbol));
    const known = own(SUBS, name) ?? [];
    const extra = [...new Set(rest.map((m) => m.subgroup))].filter((s) => !known.includes(s)).sort();
    const order = known.filter((s) => s !== "Unidentified").concat(extra, known.includes("Unidentified") ? ["Unidentified"] : []);
    const subs = order.map((s) => ({ name: s, label: subLabel(s), rows: rest.filter((m) => m.subgroup === s).sort((a, b) => a.name.localeCompare(b.name)) })).filter((s) => s.rows.length);
    const main = head.concat(rest);
    const count = (t: Trend) => main.filter((m) => m.trend === t).length;
    return { name, noun: noun(name), head, subs, more: rest.length, tally: { up: count("up"), flat: count("flat"), down: count("down") } };
  });
  return { groups, by, kids, home: (s) => root.get(s) ?? s };
}

/** The nine inputs of the reading as two lines, markets that moved first (stable), flat and missing after. */
export function whyRows(doc: Sentiment): { label: string; items: { symbol: string; name: string; trend: Trend | null }[] }[] {
  return WHY.map(({ label, symbols }) => ({
    label,
    items: symbols.map((symbol) => ({ symbol, name: SHORT[symbol], trend: doc.summary.inputs[symbol] ?? null }))
      .map((it, i) => ({ it, i }))
      .sort((a, b) => Number(!a.it.trend || a.it.trend === "flat") - Number(!b.it.trend || b.it.trend === "flat") || a.i - b.i)
      .map(({ it }) => it),
  }));
}

// ---------- search (on the client: the data is already loaded) ----------
const WORDS = /[\s(),/-]+/;
function score(m: Market, q: string): number | null {
  const U = q.toUpperCase(), L = q.toLowerCase(), nm = m.name.toLowerCase();
  if (m.symbol.toUpperCase() === U) return 0;
  if (m.etf && m.etf.toUpperCase() === U) return 1;
  if (m.symbol.toUpperCase().startsWith(U)) return 2;
  if (m.etf && m.etf.toUpperCase().startsWith(U)) return 3;
  if (!/[\p{L}\p{N}]/u.test(q)) return null;   // "(" or "-" alone would match half the names
  if (nm.split(WORDS).some((w) => w.startsWith(L))) return 4;
  if (nm.includes(L)) return 5;
  return null;
}
/** Every hit, best first: exact code, exact ETF, code prefix, ETF prefix, a word of the name, the name containing it. Ties: main listings before smaller
 *  ones, then headline markets, then A-Z. */
export function find(doc: Sentiment, lay: Layout, query: string): Market[] {
  const q = query.trim();
  if (!q) return [];
  const headline = new Set(doc.headline.map((h) => h.symbol));
  return doc.markets.map((m) => ({ m, s: score(m, q) })).filter((x): x is { m: Market; s: number } => x.s != null)
    .sort((a, b) => a.s - b.s || Number(lay.home(a.m.symbol) !== a.m.symbol) - Number(lay.home(b.m.symbol) !== b.m.symbol)
      || Number(headline.has(b.m.symbol)) - Number(headline.has(a.m.symbol)) || a.m.name.localeCompare(b.m.name))
    .map((x) => x.m);
}
/** What a search row says under the name: `ETF · subgroup`, or `with S&P 500` for a smaller listing. */
export function hitSub(m: Market, lay: Layout): string[] {
  const home = lay.home(m.symbol);
  if (home !== m.symbol) return [`with ${lay.by.get(home)?.name ?? home}`];
  return [m.etf, m.subgroup === "Unidentified" ? null : m.subgroup === "Other" ? m.group : m.subgroup].filter((b): b is string => !!b);
}

// ---------- the chart ----------
/** Simple moving average; null until `n` closes exist. */
export function average(close: number[], n: number): (number | null)[] {
  const out: (number | null)[] = [];
  let sum = 0;
  for (let i = 0; i < close.length; i++) { sum += close[i]; if (i >= n) sum -= close[i - n]; out.push(i >= n - 1 ? sum / n : null); }
  return out;
}
/** The market's own price precision: the most decimals among its last 20 closes (so the averages read like prices). */
export function decimals(close: number[]): number {
  const last = close[close.length - 1] ?? 0;
  const cap = Math.abs(last) >= 1 ? 4 : 7;
  let most = 0;
  for (const v of close.slice(-20)) {
    const s = String(v);
    if (s.includes("e")) { most = cap; break; }
    most = Math.max(most, (s.split(".")[1] ?? "").length);
  }
  return Math.min(cap, most);
}
export const price = (v: number, dp: number) => minus(v.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp }));
/** Gridline step: a round value that gives about three lines. */
export function niceStep(lo: number, hi: number): number {
  const r = (hi - lo) / 3 || 1, e = 10 ** Math.floor(Math.log10(r)), f = r / e;
  return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * e;
}
/** A gridline's label. Enough decimals to tell neighbouring lines apart (a step of 0.5 at a price of 131 needs one), whatever the size of the price. */
export function axisLabel(v: number, step = 1): string {
  const a = Math.abs(v);
  if (a >= 10000 && step >= 100) return minus((v / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "k");
  const need = Math.min(5, Math.max(0, -Math.floor(Math.log10(step) + 1e-9)));
  return minus(v.toLocaleString("en-US", { minimumFractionDigits: need, maximumFractionDigits: need }));
}
/** x labels on the first session of Jan, Apr, Jul and Oct (never the very first point). */
export function quarterTicks(dates: string[]): [number, string][] {
  const out: [number, string][] = [];
  let prev = -1;
  dates.forEach((s, i) => { const t = parts(s); if (t.m !== prev) { if (i > 0 && t.m % 3 === 0) out.push([i, MON[t.m]]); prev = t.m; } });
  return out;
}
