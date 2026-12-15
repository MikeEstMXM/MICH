"use client";
import type { Sym } from "@/lib/symbols";
import { Seg } from "./Seg";

/** The index: the first choice, one quiet control at the top of the blocks (Start and composer). The index decides the options as well as the shares, so it sits above Holding.
 *  Everything else on the page just says the index's name. */
export function IndexBlock({ syms, value, onPick }: { syms: Sym[]; value: Sym; onPick: (s: Sym) => void }) {
  if (syms.length < 2 && syms[0] === value) return null;
  return (
    <section className="cmp-index field" aria-label="Index">
      <span className="label">Index</span>
      <Seg label="Index" options={syms.map((s) => [s, s] as [Sym, string])} value={value} onPick={onPick} />
    </section>
  );
}
