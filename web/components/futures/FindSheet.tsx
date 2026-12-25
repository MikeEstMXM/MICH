"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { dir, find, hitSub, pct, price, type Board, type Layout } from "@/lib/futures";
import type { TrendRead } from "@/lib/futures-trend";
import { joinMeta } from "@/lib/meta";
import { Icon } from "../Icon";
import { emptyRead, TrendMark } from "./Rows";

/** Search by code, ETF or name, over every market (the board is already loaded), smaller listings included. Full screen on phones, a popover under the field
 *  on desktop (CSS decides). Arrow keys move, Enter picks, Esc closes; focus stays inside. A row ends with the price and change (Prices) or the trend mark (Trend). */
export function FindSheet({ board, lay, view, reads, onPick, onClose }: {
  board: Board; lay: Layout; view: "prices" | "trend"; reads: Map<string, TrendRead>; onPick: (symbol: string) => void; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const hits = useMemo(() => find(board, lay, q), [board, lay, q]);
  const cur = Math.min(active, Math.max(0, hits.length - 1));
  // the sheet is shown by a body class (sim.css); it goes on before the input is focused, which a hidden input would refuse
  useEffect(() => { document.body.classList.add("search-open"); input.current?.focus(); return () => document.body.classList.remove("search-open"); }, []);
  useEffect(() => { root.current?.querySelector(".kbd")?.scrollIntoView({ block: "nearest" }); }, [cur, hits]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); onClose(); }
      else if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(hits.length - 1, Math.min(a, hits.length - 1) + 1)); }
      else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, Math.min(a, hits.length - 1) - 1)); }
      else if (e.key === "Enter" && hits[cur] && document.activeElement === input.current) { e.preventDefault(); onPick(hits[cur].symbol); }
      else if (e.key === "Tab") {
        const f = root.current?.querySelectorAll<HTMLElement>("input, button");
        if (!f?.length) return;
        const first = f[0], last = f[f.length - 1], at = document.activeElement;
        if (!root.current?.contains(at) || (e.shiftKey && at === first) || (!e.shiftKey && at === last)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [hits, cur, onClose, onPick]);

  const term = q.trim();
  return (
    <>
      <div className="sheet-backdrop" onClick={onClose} style={{ display: "block" }} />
      <div className="sheet fut-sheet" ref={root} role="dialog" aria-modal="true" aria-label="Find a market">
        <div className="sheet-head">
          <label className="input"><Icon name="search" />
            <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setActive(0); }} placeholder="Name, code or ETF" autoComplete="off"
              autoCapitalize="characters" spellCheck={false} aria-label="Find a market by name, code or ETF" maxLength={40} />
          </label>
          <button className="text-btn cancel" type="button" onClick={onClose}>Cancel</button>
        </div>
        <div className="sheet-list">
          {term && !hits.length && <div className="no-match"><h3>No market matches &ldquo;{term}&rdquo;</h3></div>}
          {hits.map((m, i) => {
            const sub = hitSub(m, lay);
            return (
              <button key={m.symbol} type="button" className={`result-row${i === cur ? " kbd" : ""}`} onClick={() => onPick(m.symbol)}>
                <span className="sym">{m.symbol}</span>
                <span className="who">
                  <span className="name">{m.name}</span>
                  {sub.length > 0 && <span className="sub">{joinMeta(sub)}</span>}
                </span>
                <span className="end">
                  {view === "trend" ? <TrendMark trend={(reads.get(m.symbol) ?? emptyRead).state} />
                    : <span className="rp"><span className="px">{price(m.price, m.decimals)}</span><span className={`ch ${dir(m.change_pct, 2)}`}>{pct(m.change_pct)}</span></span>}
                </span>
              </button>
            );
          })}
        </div>
      </div>
    </>
  );
}
