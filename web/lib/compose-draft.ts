import type { Exit, Kind, Leg, PreviewLeg, Qty, Side, Spec, Strike, When, Fact } from "./compose";
import { shortPeriod } from "./options";
import type { Sym } from "./symbols";
import { isSym, symOf } from "./symbols";

/** The composer's editing rules and words, as pure functions on a spec (the page's draft). Nothing here touches the DOM or the network,
 *  so the tests pin it. The API is the authority on what is valid; these keep the controls inside bounds it accepts. */

export const MINUS = "\u2212";
export const DTES = [21, 30, 45, 60];
export const SMA_CHOICES = [20, 50, 100, 200];
export const STRIKE_MIN = 70, STRIKE_MAX = 130; // the price line and the chart drag; the API takes 50-200
export const PER100 = { min: 0.1, max: 2, step: 0.1 };
export const BUDGET = { min: 0.1, max: 5, step: 0.1 };
export const DELTA = { min: 0.05, max: 0.5, step: 0.01 };
export const IV = { min: 8, max: 60 };
export const MAX_LEGS = 4;

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
export const r1 = (x: number) => Math.round(x * 10) / 10;
const n = (x: number) => String(Math.round(x * 1e4) / 1e4);

export const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x));

// ---- reading a leg -------------------------------------------------------------------------------------------------------
export const isPct = (l: Leg): l is Leg & { strike: { pct_of_spot: number } } => "pct_of_spot" in l.strike;
export const isPer100 = (l: Leg): l is Leg & { qty: { per_100_shares: number } } => "per_100_shares" in l.qty;
export const exitOf = (l: Leg): Exit => l.exit ?? { type: "expiry" };
export const strikeValue = (l: Leg): number => (isPct(l) ? l.strike.pct_of_spot : (l.strike as { delta: number }).delta);
/** `95%` or `\u03940.25` */
export const strikeText = (l: Leg): string => (isPct(l) ? `${n(l.strike.pct_of_spot)}%` : `\u0394${(l.strike as { delta: number }).delta.toFixed(2)}`);
const sideWord = (s: Side) => (s === "buy" ? "Buy" : "Sell");
export const legTitle = (l: Leg): string => `${sideWord(l.side)} ${l.type}`;

/** `1 per 100 shares` / `1.5% a year`, then ` \u00b7 close at 7 days left` / take profit / stop. */
export function legSub(l: Leg): string {
  const size = isPer100(l) ? `${n(l.qty.per_100_shares)} per 100 shares` : `${n((l.qty as { risk_budget_pct: number }).risk_budget_pct)}% a year`;
  const x = exitOf(l);
  const exit = x.type === "close_at_dte" ? `close at ${x.dte} days left` : x.type === "take_profit_pct" ? `take profit at ${n(x.pct)}%` : x.type === "stop_loss_pct" ? `stop at ${n(x.pct)}% loss` : "";
  return [size, exit].filter(Boolean).join(" \u00b7 ");
}

// ---- conditions: at most one of each kind --------------------------------------------------------------------------------
export type CondKind = "sma" | "iv";
export interface Cond { kind: CondKind; side: "above" | "below"; value: number }
export function conditions(when: When): Cond[] {
  const out: Cond[] = [];
  if (when.vs_sma) out.push({ kind: "sma", side: when.vs_sma.side, value: when.vs_sma.days });
  if (when.iv) out.push({ kind: "iv", side: when.iv.side, value: when.iv.pct });
  return out;
}
export const conditionText = (c: Cond, sym: Sym = "SPY"): string => (c.kind === "sma" ? `${sym} ${c.side} its ${c.value}-day average` : `Implied volatility ${c.side} ${c.value}%`);

// ---- editing ---------------------------------------------------------------------------------------------------------------
const withLeg = (s: Spec, i: number, f: (l: Leg) => Leg): Spec => ({ ...s, legs: s.legs.map((l, j) => (j === i ? f(l) : l)) });
export const withoutSnap = (st: Strike): Strike => ("pct_of_spot" in st ? { pct_of_spot: st.pct_of_spot } : st);

/** The strategy's index. Everything else in the spec is kept: legs are % of spot or deltas, so they mean the same on the other index. */
/** A template (SPY's spec, as the API lists it) on the given index, as a fresh draft. */
export const forIndex = (s: Spec, sym: Sym): Spec => ({ ...clone(s), underlying: sym });
export const setUnderlying = (s: Spec, sym: Sym): Spec => (symOf(s) === sym && s.underlying === sym ? s : { ...s, underlying: sym });

export function setCore(s: Spec, pct: number): Spec { return { ...s, core: { pct: clamp(Math.round(pct / 5) * 5, 0, 100) } }; }
/** The core stepper and the typed value can be any whole percent. */
export function setCoreExact(s: Spec, pct: number): Spec { return { ...s, core: { pct: clamp(Math.round(pct), 0, 100) } }; }

export function setDte(s: Spec, dte: number): Spec {
  return { ...s, dte, legs: s.legs.map((l) => { const x = exitOf(l); return x.type === "close_at_dte" && x.dte > dte - 1 ? { ...l, exit: { type: "close_at_dte", dte: Math.max(1, dte - 1) } } : l; }) };
}

/** A new leg: a bought put at 95%, or a sold call at 105% when there is already a bought put. */
export function addLeg(s: Spec): Spec {
  if (s.legs.length >= MAX_LEGS) return s;
  const hasPut = s.legs.some((l) => l.type === "put" && l.side === "buy");
  const leg: Leg = hasPut ? { side: "sell", type: "call", strike: { pct_of_spot: 105 }, qty: { per_100_shares: 1 } } : { side: "buy", type: "put", strike: { pct_of_spot: 95 }, qty: { per_100_shares: 1 } };
  return { ...s, legs: [...s.legs, leg] };
}
export const removeLeg = (s: Spec, i: number): Spec => ({ ...s, legs: s.legs.filter((_, j) => j !== i) });

/** The range an exit's percentage may take: a sold option's profit and a bought option's loss stop at 90 (the API refuses 100 and over: it could never trigger). */
export function exitRange(side: Side, type: "take_profit_pct" | "stop_loss_pct"): { min: number; max: number; step: number; start: number } {
  const closeToAll = (side === "sell") === (type === "take_profit_pct"); // sold + profit, bought + loss
  return closeToAll ? { min: 10, max: 90, step: 10, start: 50 } : { min: 10, max: 500, step: 10, start: 100 };
}
function fitExit(side: Side, x: Exit): Exit {
  if (x.type === "take_profit_pct" || x.type === "stop_loss_pct") { const r = exitRange(side, x.type); return { type: x.type, pct: clamp(x.pct, r.min, r.max) }; }
  return x;
}

export function setSide(s: Spec, i: number, side: Side): Spec {
  return withLeg(s, i, (l) => {
    const qty: Qty = side === "sell" && !isPer100(l) ? { per_100_shares: 1 } : l.qty; // Budget sizing is for bought legs only
    return { ...l, side, qty, exit: fitExit(side, exitOf(l)), strike: withoutSnap(l.strike) };
  });
}
/** Switching put/call mirrors a % strike to the other side of spot (95% put -> 105% call). */
export function setType(s: Spec, i: number, type: Kind): Spec {
  if (s.legs[i]?.type === type) return s;
  return withLeg(s, i, (l) => {
    const strike: Strike = isPct(l) ? { pct_of_spot: clamp(Math.round(200 - l.strike.pct_of_spot), STRIKE_MIN, STRIKE_MAX) } : l.strike;
    return { ...l, type, strike };
  });
}
export const setStrikePct = (s: Spec, i: number, pct: number): Spec =>
  withLeg(s, i, (l) => (!isPct(l) ? l : { ...l, strike: { ...l.strike, pct_of_spot: clamp(Math.round(pct), STRIKE_MIN, STRIKE_MAX) } }));
export const setDelta = (s: Spec, i: number, d: number): Spec =>
  withLeg(s, i, (l) => ({ ...l, strike: { delta: clamp(Math.round(d * 100) / 100, DELTA.min, DELTA.max) } }));
/** % -> delta starts from the leg's delta today when the preview knows it; delta -> % from the strike it resolves to. */
export function setStrikeMode(s: Spec, i: number, mode: "pct" | "delta", today?: PreviewLeg): Spec {
  const l = s.legs[i];
  if (!l || isPct(l) === (mode === "pct")) return s;
  if (mode === "delta") return setDelta(s, i, today ? today.delta : l.type === "put" ? 0.15 : 0.25);
  return withLeg(s, i, (x) => ({ ...x, strike: { pct_of_spot: clamp(Math.round(today ? today.strike_pct : x.type === "put" ? 95 : 105), STRIKE_MIN, STRIKE_MAX) } }));
}
export function setQtyMode(s: Spec, i: number, mode: "per100" | "budget"): Spec {
  return withLeg(s, i, (l) => (l.side === "sell" || isPer100(l) === (mode === "per100") ? l : { ...l, qty: mode === "per100" ? { per_100_shares: 1 } : { risk_budget_pct: 1.5 } }));
}
export function setQtyValue(s: Spec, i: number, v: number): Spec {
  return withLeg(s, i, (l) => ({ ...l, qty: isPer100(l) ? { per_100_shares: clamp(r1(v), PER100.min, PER100.max) } : { risk_budget_pct: clamp(r1(v), BUDGET.min, BUDGET.max) } }));
}
export type ExitMode = "expiry" | "close_at_dte" | "take_profit_pct" | "stop_loss_pct";
export function setExitMode(s: Spec, i: number, mode: ExitMode): Spec {
  return withLeg(s, i, (l) => {
    if (mode === "expiry") return { ...l, exit: { type: "expiry" } };
    if (mode === "close_at_dte") return { ...l, exit: { type: "close_at_dte", dte: Math.min(7, s.dte - 1) } };
    return { ...l, exit: { type: mode, pct: exitRange(l.side, mode).start } };
  });
}
export function setExitValue(s: Spec, i: number, v: number): Spec {
  return withLeg(s, i, (l) => {
    const x = exitOf(l);
    if (x.type === "close_at_dte") return { ...l, exit: { type: x.type, dte: clamp(Math.round(v), 1, s.dte - 1) } };
    if (x.type === "expiry") return l;
    return { ...l, exit: fitExit(l.side, { type: x.type, pct: Math.round(v) } as Exit) };
  });
}

export function addCondition(s: Spec): Spec {
  if (s.when.vs_sma && s.when.iv) return s;
  return { ...s, when: s.when.vs_sma ? { ...s.when, iv: { side: "below", pct: 25 } } : { ...s.when, vs_sma: { side: "above", days: 200 } } };
}
export function removeCondition(s: Spec, kind: CondKind): Spec {
  const when: When = { ...s.when };
  delete when[kind === "sma" ? "vs_sma" : "iv"];
  return { ...s, when };
}
export function setCondKind(s: Spec, from: CondKind, to: CondKind): Spec {
  if (from === to || (to === "sma" ? s.when.vs_sma : s.when.iv)) return s;
  const side = (from === "sma" ? s.when.vs_sma : s.when.iv)?.side ?? "above";
  const when: When = { ...s.when };
  delete when[from === "sma" ? "vs_sma" : "iv"];
  if (to === "sma") when.vs_sma = { side, days: 200 }; else when.iv = { side, pct: 25 };
  return { ...s, when };
}
export function setCondSide(s: Spec, kind: CondKind, side: "above" | "below"): Spec {
  return { ...s, when: { ...s.when, ...(kind === "sma" && s.when.vs_sma ? { vs_sma: { ...s.when.vs_sma, side } } : {}), ...(kind === "iv" && s.when.iv ? { iv: { ...s.when.iv, side } } : {}) } };
}
export function setCondValue(s: Spec, kind: CondKind, v: number): Spec {
  return { ...s, when: { ...s.when, ...(kind === "sma" && s.when.vs_sma ? { vs_sma: { ...s.when.vs_sma, days: Math.round(v) } } : {}),
    ...(kind === "iv" && s.when.iv ? { iv: { ...s.when.iv, pct: clamp(Math.round(v), IV.min, IV.max) } } : {}) } };
}

/** The Settings of a saved strategy on /options: Holding, one row per leg (`Buy put` -> `90% \u00b7 1 per 100`), Days to expiry, Only when. */
export function savedFacts(s: Spec): [string, string][] {
  const sym = symOf(s);
  const out: [string, string][] = [["Holding", `${n(s.core.pct)}% ${sym}`]];
  for (const l of s.legs) {
    const size = isPer100(l) ? `${n(l.qty.per_100_shares)} per 100` : `${n((l.qty as { risk_budget_pct: number }).risk_budget_pct)}% a year`;
    const x = exitOf(l);
    const exit = x.type === "close_at_dte" ? `close at ${x.dte} days left` : x.type === "take_profit_pct" ? `take profit at ${n(x.pct)}%` : x.type === "stop_loss_pct" ? `stop at ${n(x.pct)}% loss` : "";
    out.push([legTitle(l), [strikeText(l), size, exit].filter(Boolean).join(" \u00b7 ")]);
  }
  if (s.legs.length) out.push(["Days to expiry", String(s.dte)]);
  const when = conditions(s.when).map((c) => conditionText(c, sym));
  out.push(["Only when", when.length ? when.join(" and ") : "Always"]);
  return out;
}

// ---- same strategy? (the name is not part of it) -----------------------------------------------------------------------------
const stable = (x: unknown): string => JSON.stringify(x, (_k, v) => (v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v));
export const sameSpec = (a: Spec, b: Spec): boolean => stable({ ...a, name: undefined }) === stable({ ...b, name: undefined });

// ---- the auto name -----------------------------------------------------------------------------------------------------------
const sv = (l: Leg) => (isPct(l) ? n(l.strike.pct_of_spot) : `\u0394${Math.round((l.strike as { delta: number }).delta * 100)}`);
export function autoName(s: Spec): string {
  const L = s.legs, has = (side: Side, type: Kind) => L.filter((l) => l.side === side && l.type === type);
  const bp = has("buy", "put"), sp = has("sell", "put"), sc = has("sell", "call"), bc = has("buy", "call");
  const pc = s.core.pct, sym = symOf(s);
  if (!L.length) return pc === 100 ? `${sym} only` : `${sym} ${pc}%`;
  if (L.length === 2 && bp.length === 1 && sc.length === 1) return `Collar ${sv(bp[0])}/${sv(sc[0])}`;
  if (L.length === 1 && sc.length === 1) return `${isPer100(sc[0]) && sc[0].qty.per_100_shares < 1 ? "Partial covered call" : "Covered call"} ${sv(sc[0])}`;
  if (L.length === 3 && bp.length === 1 && sp.length === 1 && sc.length === 1) return `Put-spread collar ${sv(bp[0])}/${sv(sp[0])}/${sv(sc[0])}`;
  if (L.length === 1 && bp.length === 1) return `Protective put ${sv(bp[0])}`;
  if (L.length === 2 && bp.length === 1 && sp.length === 1) return `Put spread ${sv(bp[0])}/${sv(sp[0])}`;
  if (L.length === 1 && bc.length === 1) return `Long call ${sv(bc[0])}`;
  return "Custom strategy";
}

// ---- the shape ---------------------------------------------------------------------------------------------------------------
export const MOVES = Array.from({ length: 121 }, (_, i) => Math.round((-0.3 + i * 0.005) * 1e4) / 1e4);

/** The payoff at expiry as the API draws it (api/mich_composer/preview.py), from what a preview told us about each leg: where it
 *  resolves and what it costs. Used while a strike is being dragged, before the API's own curve arrives, and for a spec the API
 *  refuses. `null` when the legs have changed since that preview. */
export function localCurve(spec: Spec, legs: PreviewLeg[]): number[] | null {
  if (legs.length !== spec.legs.length) return null;
  const f = spec.core.pct / 100;
  return MOVES.map((m) => {
    let pnl = f * m;
    spec.legs.forEach((l, i) => {
      const info = legs[i];
      const k = (isPct(l) ? l.strike.pct_of_spot : info.strike_pct) / 100, prem = info.premium_pct / 100;
      const intrinsic = l.type === "call" ? Math.max(0, 1 + m - k) : Math.max(0, k - (1 + m));
      const sgn = l.side === "buy" ? 1 : -1;
      if (isPer100(l)) pnl += f * l.qty.per_100_shares * sgn * (intrinsic - prem);
      else if (prem > 1e-6) pnl += ((l.qty as { risk_budget_pct: number }).risk_budget_pct / 100 * spec.dte / 365) / prem * sgn * (intrinsic - prem);
    });
    return pnl;
  });
}

const DOMAINS = [0.1, 0.2, 0.3, 0.5, 1, 2];
/** The y range snaps to +-10, 20 or 30% (then 50, 100, 200 for a leveraged shape): the smallest that holds the strategy, so a change shows as movement, not a rescale. */
export function domainFor(curve: number[]): number {
  const ext = Math.max(...curve.map(Math.abs));
  return DOMAINS.find((d) => ext <= d + 1e-9) ?? DOMAINS[DOMAINS.length - 1];
}

// ---- the sentence: what changed ----------------------------------------------------------------------------------------------
export interface Piece { text: string; changed: boolean }
/** The sentence as pieces, each run of words that are new marked as changed. A word diff by longest common subsequence, so a change that recurs
 *  (`Hold SPY. ... only when SPY is above`) marks each changed word, not the span between the first and the last. Nothing is marked the first time,
 *  when nothing differs, or when words were only removed. */
export function wordDiff(prev: string | null, next: string): Piece[] {
  if (!prev || prev === next) return [{ text: next, changed: false }];
  const A = prev.split(" "), B = next.split(" ");
  const L: number[][] = Array.from({ length: A.length + 1 }, () => new Array<number>(B.length + 1).fill(0));
  for (let i = A.length - 1; i >= 0; i--) for (let j = B.length - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const kept = new Array<boolean>(B.length).fill(false);
  for (let i = 0, j = 0; i < A.length && j < B.length;) {
    if (A[i] === B[j]) { kept[j] = true; i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) i++; else j++;
  }
  if (kept.every(Boolean)) return [{ text: next, changed: false }];
  const runs: { words: string[]; changed: boolean }[] = [];
  B.forEach((w, j) => {
    const changed = !kept[j], last = runs[runs.length - 1];
    if (last && last.changed === changed) last.words.push(w); else runs.push({ words: [w], changed });
  });
  // the space between two runs belongs to the unchanged one, so an underline never runs under a space
  return runs.map((r, k) => ({ changed: r.changed, text: (k > 0 && !r.changed ? " " : "") + r.words.join(" ") + (k < runs.length - 1 && !r.changed ? " " : "") }));
}

// ---- facts ---------------------------------------------------------------------------------------------------------------------
/** The first fact that stops Run, as the line under the buttons: `Needs 100 shares per short call \u00b7 leg 2`. */
export function whyBlocked(facts: Fact[]): string[] | null {
  const f = facts.find((x) => x.blocking);
  if (!f) return null;
  return [...tidy(f.text).split(" \u00b7 "), ...(f.leg != null ? [`leg ${f.leg + 1}`] : [])];
}
/** A fact as a short line: no full stop at the end. */
export const tidy = (t: string): string => t.trim().replace(/\.$/, "");
export const factsOfLeg = (facts: Fact[], i: number): Fact[] => facts.filter((f) => f.leg === i);
export const factsOfSpec = (facts: Fact[]): Fact[] => facts.filter((f) => f.leg == null);

// ---- period and dates ----------------------------------------------------------------------------------------------------------
export type Dates = { from: string; to: string };
const DAY = 86_400_000;
export const daysBetween = (a: string, b: string): number => (Date.parse(b + "T00:00:00Z") - Date.parse(a + "T00:00:00Z")) / DAY;
/** Custom dates the API would take: both inside the data, at least `minDays` apart. */
export function validDates(d: Dates, min: string, max: string, minDays: number): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(d.from) && /^\d{4}-\d{2}-\d{2}$/.test(d.to) && d.from >= min && d.to <= max && daysBetween(d.from, d.to) >= minDays;
}
/** `Run 2010\u201323` (`chipLabel`: how the index labels the chip, `2012\u201323` on QQQ), or for custom dates `Run 2015\u201319` (a single year reads as that year). */
export function runLabel(period: string, custom: Dates | null, chipLabel?: string): string {
  if (!custom) return `Run ${chipLabel ?? shortPeriod(period)}`;
  const a = custom.from.slice(0, 4), b = custom.to.slice(0, 4);
  return a === b ? `Run ${a}` : `Run ${a}\u2013${custom.to.slice(2, 4)}`;
}

// ---- the draft in localStorage --------------------------------------------------------------------------------------------------
export const DRAFT_KEY = "mich-compose-draft";
export interface Draft { spec: Spec; from: string | null; savedId: string | null; savedName: string | null; period: string; custom: Dates | null }

const num = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const obj = (x: unknown): x is Record<string, unknown> => !!x && typeof x === "object" && !Array.isArray(x);
const sideOk = (x: unknown) => x === "above" || x === "below";
function legOk(l: unknown): boolean {
  if (!obj(l) || (l.side !== "buy" && l.side !== "sell") || (l.type !== "put" && l.type !== "call")) return false;
  if (!obj(l.strike) || !(num(l.strike.pct_of_spot) || num(l.strike.delta))) return false;
  if (!obj(l.qty) || !(num(l.qty.per_100_shares) || num(l.qty.risk_budget_pct))) return false;
  if (l.exit === undefined) return true;
  const x = l.exit;
  if (!obj(x)) return false;
  return x.type === "expiry" || (x.type === "close_at_dte" && num(x.dte)) || ((x.type === "take_profit_pct" || x.type === "stop_loss_pct") && num(x.pct));
}
/** Structural check on something read back from storage: enough that the page cannot crash on it (every number the page formats is a finite
 *  number, every object it reads exists). The API still validates the spec itself. */
export function isSpec(x: unknown): x is Spec {
  if (!obj(x) || x.version !== 2 || (x.underlying !== undefined && !isSym(x.underlying)) || !obj(x.core) || !num(x.core.pct) || !num(x.dte) || !Array.isArray(x.legs) || x.legs.length > MAX_LEGS || !x.legs.every(legOk) || !obj(x.when)) return false;
  const w = x.when;
  if (w.vs_sma !== undefined && !(obj(w.vs_sma) && sideOk(w.vs_sma.side) && num(w.vs_sma.days))) return false;
  if (w.iv !== undefined && !(obj(w.iv) && sideOk(w.iv.side) && num(w.iv.pct))) return false;
  return true;
}
/** A draft stored by the version-1 page (core.spy_pct, when.spy_vs_sma) read as version 2 (SPY). Only what the old page could have written is renamed. */
export function migrateV1(x: unknown): unknown {
  if (!obj(x) || x.version !== 1) return x;
  const core = obj(x.core) ? { pct: x.core.spy_pct } : x.core;
  const when = obj(x.when) ? Object.fromEntries(Object.entries(x.when).map(([k, v]) => [k === "spy_vs_sma" ? "vs_sma" : k, v])) : x.when;
  return { ...x, version: 2, underlying: "SPY", core, when };
}
export function parseDraft(raw: string | null): Draft | null {
  try {
    const d = JSON.parse(raw ?? "null") as Draft | null;
    if (d && typeof d === "object") d.spec = migrateV1(d.spec) as Spec;
    if (!d || !isSpec(d.spec)) return null;
    const dates = d.custom && typeof d.custom.from === "string" && typeof d.custom.to === "string" ? { from: d.custom.from, to: d.custom.to } : null;
    return { spec: d.spec, from: typeof d.from === "string" ? d.from : null, savedId: typeof d.savedId === "string" ? d.savedId : null, savedName: typeof d.savedName === "string" ? d.savedName : null,
      period: typeof d.period === "string" ? d.period : "2010-2023", custom: dates };
  } catch { return null; }
}
