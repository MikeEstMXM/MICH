import type { Fill, Form, Holding, Meta, Period } from "./types";
import { PERIODS } from "./types";

/** The URL is the state. Names match the API's query parameters one to one, plus ``r=1`` ("this link is a run"). */
const trimNum = (x: number): string => String(Number(x.toFixed(4)));

export function toParams(f: Form, meta: Meta | null, opts: { run?: boolean } = {}): URLSearchParams {
  const sp = new URLSearchParams();
  if (f.holdings.length) sp.set("h", f.holdings.map((h) => `${h.id}:${trimNum(h.weight)}`).join(","));
  sp.set("from", f.from);
  sp.set("to", f.to);
  if (f.period !== "Custom") sp.set("p", f.period); // a label only: the resolved from/to above are what runs
  sp.set("a", trimNum(f.amount));
  sp.set("s", f.strategy);
  const spec = meta?.strategies.find((s) => s.key === f.strategy);
  for (const p of spec?.params ?? []) sp.set(p.name, f.sparams[p.name] ?? String(p.default));
  sp.set("b", f.bench.id);
  sp.set("fee", trimNum(f.fee));
  sp.set("slip", trimNum(f.slip));
  sp.set("fill", f.fill);
  if (opts.run) sp.set("r", "1");
  return sp;
}

/** The query string the API gets: the same, without the web-only ``r``. */
export function apiParams(f: Form, meta: Meta | null): URLSearchParams {
  return toParams(f, meta);
}

export interface Parsed {
  holdings: { id: string; weight: number }[];
  from?: string; to?: string; period?: Period | "Custom";
  amount?: number; strategy?: string; sparams: Record<string, string>; bench?: string; fee?: number; slip?: number; fill?: Fill;
  run: boolean;
}

const finite = (s: string | null): number | undefined => {
  if (s == null || s.trim() === "") return undefined;
  const n = Number(s);
  return Number.isFinite(n) ? n : undefined;
};
const isDate = (s: string | null): s is string => !!s && /^\d{4}-\d{2}-\d{2}$/.test(s);

export function parseParams(sp: URLSearchParams, meta: Meta | null): Parsed {
  const holdings: Parsed["holdings"] = [];
  for (const part of (sp.get("h") ?? "").split(",")) {
    if (!part) continue;
    const [id, w] = part.split(":");
    const weight = finite(w ?? null);
    if (id && /^[A-Za-z][A-Za-z0-9.\-]{0,9}(@\d{4}-\d{2}-\d{2})?$/.test(id)) {
      holdings.push({ id: id.includes("@") ? id : id.toUpperCase(), weight: weight ?? 0 });
    }
  }
  const p = sp.get("p");
  const spec = meta?.strategies.find((s) => s.key === sp.get("s"));
  const sparams: Record<string, string> = {};
  for (const prm of spec?.params ?? []) { const v = sp.get(prm.name); if (v != null) sparams[prm.name] = v; }
  const fill = sp.get("fill");
  return {
    holdings: holdings.slice(0, 50),
    from: isDate(sp.get("from")) ? sp.get("from")! : undefined, to: isDate(sp.get("to")) ? sp.get("to")! : undefined,
    period: p && (PERIODS as readonly string[]).includes(p) ? (p as Period) : undefined,
    amount: finite(sp.get("a")), strategy: sp.get("s") ?? undefined, sparams,
    bench: sp.get("b") ? (sp.get("b")!.includes("@") ? sp.get("b")! : sp.get("b")!.toUpperCase()) : undefined,
    fee: finite(sp.get("fee")), slip: finite(sp.get("slip")),
    fill: fill === "open" || fill === "close" ? fill : undefined, run: sp.get("r") === "1",
  };
}

export const holdingsFromParsed = (h: Parsed["holdings"]): Holding[] =>
  h.map((x) => ({ id: x.id, symbol: x.id.split("@")[0], name: null, weight: x.weight }));
