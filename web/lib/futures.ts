import { MINUS } from "./format";

/** The futures pages (/options/futures and /options/futures/trend): the shapes /api/options/futures* serve (api/mich_api/futures.py), the clients for
 *  them, and every rule the pages follow that is not markup: where each market sits, search, number and date formats, the words.
 *  Spec: ~/boss/projects/mich-sentiment/design-v2/spec.md. The averages and their lengths are in futures-trend.ts, the chart's ticks in futures-chart.ts. */

export interface Positioning { side: string; net_pct: number; percentile: number | null; change_pts: number | null; report_date: string; participant: string }
/** A contract's last price. */
export interface Quote {
  contract: string; expiry: string; price: number; date: string; change: number | null; change_pct: number | null; volume: number; open_interest: number | null;
}
interface Ident {
  symbol: string; name: string; group: string; subgroup: string; etf: string | null; main: string | null; relation: string | null; headline: boolean;
  currency: string | null; unit: string | null;
  /** how many decimals this market's prices are shown with (the job decides: api/mich_api/futures.py) */
  decimals: number;
}
/** A board row: the market and its most active contract. */
export interface Market extends Ident, Quote { expiries: number }
export interface Board {
  schema: number; as_of: string; positioning_as_of: string | null; version: string; groups: string[]; headline: { symbol: string; group: string }[]; markets: Market[];
}
export interface Detail extends Ident {
  as_of: string; most_active: string; expiries: Quote[]; version: string;
  history: { contract: string; dates: string[]; close: number[] };
  curve: { dates: string[]; contracts: Record<string, (number | null)[]> };
  positioning: Positioning | null;
  front: { first: string; last: string } | null;
}
export interface Front { schema: number; symbol: string; dates: string[]; close: number[] }
export interface Closes { schema: number; as_of: string; markets: { symbol: string; dates: string[]; close: number[] }[] }

/** Why a fetch failed: signed out, no data yet (the API's own 503 for it), or anything else. */
export class FuturesError extends Error {
  constructor(public kind: "signin" | "nodata" | "offline") { super(kind); }
}

async function get<T>(path: string, ok: (body: unknown) => boolean, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    // "manual": a lapsed Access session is answered with a redirect to the login host, which a script cannot follow (CORS).
    res = await fetch(path, { signal, redirect: "manual", headers: { Accept: "application/json" } });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new FuturesError("offline");
  }
  if (res.type === "opaqueredirect" || res.status === 401) throw new FuturesError("signin");
  let body: unknown;
  try { body = await res.json(); } catch (e) {
    if (signal?.aborted || (e as Error).name === "AbortError") throw e;
    throw new FuturesError("offline");
  }
  if (res.status === 503 && (body as { error?: { code?: string } })?.error?.code === "futures_unavailable") throw new FuturesError("nodata");
  if (!res.ok || !ok(body)) throw new FuturesError("offline");
  return body as T;
}
const isObject = (b: unknown): b is Record<string, unknown> => typeof b === "object" && b !== null;
const MARKET = /^[A-Z0-9]{1,12}$/;

export const getBoard = (signal?: AbortSignal) => get<Board>("/api/options/futures", (b) => isObject(b) && Array.isArray(b.markets), signal);
export const getCloses = (signal?: AbortSignal) => get<Closes>("/api/options/futures/closes", (b) => isObject(b) && Array.isArray(b.markets), signal);
export function getDetail(symbol: string, signal?: AbortSignal) {
  if (!MARKET.test(symbol)) return Promise.reject(new FuturesError("offline"));
  return get<Detail>(`/api/options/futures/${symbol}`, (b) => isObject(b) && b.symbol === symbol && Array.isArray(b.expiries) && isObject(b.history), signal);
}
export function getFront(symbol: string, signal?: AbortSignal) {
  if (!MARKET.test(symbol)) return Promise.reject(new FuturesError("offline"));
  return get<Front>(`/api/options/futures/${symbol}/front`, (b) => isObject(b) && b.symbol === symbol && Array.isArray(b.close), signal);
}

// ---------- words ----------
export const HEADING = "Market futures";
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
/** The subgroup as the market's code line shows it: `Unidentified` shows nothing, `Other` shows its group. */
export const subOf = (m: { group: string; subgroup: string }) => (m.subgroup === "Unidentified" ? null : m.subgroup === "Other" ? m.group : m.subgroup);

// ---------- dates ----------
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const parts = (iso: string) => { const [y, m, d] = iso.split("-").map(Number); return { y, m: m - 1, d }; };
/** "23 Dec", or "23 Dec 2026" with the year. */
export const day = (iso: string, year = false) => { const t = parts(iso); return `${t.d} ${MON[t.m]}${year ? " " + t.y : ""}`; };
/** A date inside the page's own year has none; another year keeps it. */
export const dayIn = (iso: string, asOf: string) => day(iso, parts(iso).y !== parts(asOf).y);
/** A contract month: "Mar 2027". */
export const month = (ym: string) => { const [y, m] = ym.split("-").map(Number); return `${MON[m - 1]} ${y}`; };
export const monthName = (m0: number) => MON[m0];

// ---------- numbers ----------
const grouped = (v: number, dp: number) => Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
const isZero = (text: string) => Number(text.replace(/,/g, "")) === 0;
/** A price: thousands separator, the market's decimals, the real minus (never on a value that rounds to zero). */
export function num(v: number, dp: number): string {
  const s = grouped(v, dp);
  return (v < 0 && !isZero(s) ? MINUS : "") + s;
}
export const price = (v: number | null | undefined, dp: number) => (v == null ? "\u2014" : num(v, dp));
/** A change: the sign always leads (+58.00, \u22123.05); a value that rounds to zero has none. */
export function signed(v: number | null | undefined, dp: number, suffix = ""): string {
  if (v == null) return "\u2014";
  const s = grouped(v, dp);
  return (isZero(s) ? "" : v > 0 ? "+" : MINUS) + s + suffix;
}
/** A percentage: two decimals everywhere. */
export const pct = (v: number | null | undefined) => signed(v, 2, "%");
/** The colour word of a change: by its sign once rounded to the shown decimals; zero is plain ink. */
export function dir(v: number | null | undefined, dp: number): "pos" | "neg" | "zero" | "none" {
  if (v == null) return "none";
  return Number(Math.abs(v).toFixed(dp)) === 0 ? "zero" : v > 0 ? "pos" : "neg";
}
/** US Treasuries as the exchange quotes them, in 32nds: 105.890625 -> 105-28.5. */
export function in32(v: number): string {
  const w = Math.floor(v), f = (v - w) * 32, a = Math.floor(f + 1e-9), r = +(f - a).toFixed(3);
  return `${w}-${String(a).padStart(2, "0")}${r ? String(r).slice(1) : ""}`;
}
export function ordinal(p: number): string {
  const n = Math.min(99, Math.max(1, Math.round(p)));
  const t = n % 100;
  return n + (t >= 11 && t <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] ?? "th");
}
/** `long 48.0%`: one decimal. */
export const funds = (p: Positioning) => `${p.side} ${Math.abs(p.net_pct).toFixed(1)}%`;
export const points = (v: number) => `${signed(v, 1)} pts`;
export const strip = (percentile: number) => Math.min(99, Math.max(1, percentile));

// ---------- where each market sits ----------
export interface GroupView {
  name: string; noun: string; head: Market[]; subs: { name: string; label: string; rows: Market[] }[]; more: number;
  /** every main listing of the group (the headline ones and the ones in "more"): the Trend tally counts these */
  main: Market[];
}
export interface Layout {
  groups: GroupView[]; by: Map<string, Market>;
  /** a smaller or duplicate listing sits under its main market: main symbol -> its listings, in the data's order */
  kids: Map<string, Market[]>;
  /** the symbol whose row holds this market: its own, or its main market's */
  home(symbol: string): string;
  /** every market that has a row of its own */
  mains: Market[];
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
export function layout(doc: Board): Layout {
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
    return { name, noun: noun(name), head, subs, more: rest.length, main: head.concat(rest) };
  });
  return { groups, by, kids, home: (s) => root.get(s) ?? s, mains: groups.flatMap((g) => g.main) };
}

// ---------- search (on the client: the board is already loaded) ----------
const WORDS = /[\s(),/&.-]+/;
function score(m: Market, q: string): number | null {
  const U = q.toUpperCase(), L = q.toLowerCase(), nm = m.name.toLowerCase();
  if (m.symbol.toUpperCase() === U) return 0;
  if (m.etf && m.etf.toUpperCase() === U) return 1;
  if (m.symbol.toUpperCase().startsWith(U)) return 2;
  if (m.etf && m.etf.toUpperCase().startsWith(U)) return 3;
  if (!/[\p{L}\p{N}]/u.test(q)) return null;   // "(" or "-" alone would match half the names
  if (nm.split(WORDS).some((w) => w.startsWith(L))) return 4;
  const plain = (t: string) => t.split(WORDS).filter(Boolean).join(" ");
  if (nm.includes(L) || plain(nm).includes(plain(L))) return 5;      // "10 year" finds "10-year Treasury note"
  return null;
}
/** Every hit, best first: exact code, exact ETF, code prefix, ETF prefix, a word of the name, the name containing it. Ties: main listings before smaller
 *  ones, then headline markets, then A-Z. */
export function find(doc: Board, lay: Layout, query: string): Market[] {
  const q = query.trim();
  if (!q) return [];
  const headline = new Set(doc.headline.map((h) => h.symbol));
  return doc.markets.map((m) => ({ m, s: score(m, q) })).filter((x): x is { m: Market; s: number } => x.s != null)
    .sort((a, b) => a.s - b.s || Number(lay.home(a.m.symbol) !== a.m.symbol) - Number(lay.home(b.m.symbol) !== b.m.symbol)
      || Number(headline.has(b.m.symbol)) - Number(headline.has(a.m.symbol)) || a.m.name.localeCompare(b.m.name))
    .map((x) => x.m);
}
/** What a search row says under the name: `ETF \u00b7 subgroup`, or `with S&P 500` for a smaller listing. */
export function hitSub(m: Market, lay: Layout): string[] {
  const home = lay.home(m.symbol);
  if (home !== m.symbol) return [`with ${lay.by.get(home)?.name ?? home}`];
  return [m.etf, subOf(m)].filter((b): b is string => !!b);
}

// ---------- an open market's expiries ----------
/** Up to this many expiries show in full; more than that show the first EXPIRIES_FIRST and a button for all of them. */
export const EXPIRIES_FULL = 15;
export const EXPIRIES_FIRST = 12;
/** The expiry rows to draw: all of them, or (above EXPIRIES_FULL, until "All N expiries" is tapped) the first EXPIRIES_FIRST. */
export function expiryRows<T>(rows: T[], all: boolean): { shown: T[]; toggle: boolean } {
  const many = rows.length > EXPIRIES_FULL;
  return { shown: many && !all ? rows.slice(0, EXPIRIES_FIRST) : rows, toggle: many };
}

// ---------- rows ----------
/** The line under a price row's name: `ES \u00b7 Mar 2027`, plus the date when the price is older than the board's. The parts, for `joinMeta`. */
export function priceSub(m: Market, asOf: string): string[] {
  return [m.symbol, month(m.expiry), m.date !== asOf ? dayIn(m.date, asOf) : ""].filter(Boolean);
}
export function priceLabel(m: Market, asOf: string): string {
  const dp = m.decimals;
  return `${m.name}, ${month(m.expiry)}, ${price(m.price, dp)}, ${signed(m.change, dp)}, ${pct(m.change_pct)}${m.date !== asOf ? `, ${dayIn(m.date, asOf)}` : ""}`;
}
/** A smaller listing's code line on its market screen: `MES \u00b7 with S&P 500`; a main market's: `ES \u00b7 SPY \u00b7 US indexes`. */
export function codeLine(m: Market, lay: Layout): { parts: string[]; main: Market | null } {
  const home = lay.home(m.symbol);
  if (home !== m.symbol) return { parts: [m.symbol], main: lay.by.get(home) ?? null };
  return { parts: [m.symbol, m.etf, subOf(m)].filter((b): b is string => !!b), main: null };
}
