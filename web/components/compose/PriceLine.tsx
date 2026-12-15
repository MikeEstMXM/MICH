"use client";
import { useRef, type KeyboardEvent, type PointerEvent } from "react";
import { STRIKE_MAX, STRIKE_MIN } from "@/lib/compose-draft";
import { num } from "@/lib/format";
import { codeLine } from "@/lib/meta";

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
/** Where a strike (a fraction of spot) sits on a 70%..130% line, as a percentage of its width. */
export const pos = (k: number): number => clamp((k - 0.7) / 0.6, 0, 1) * 100;

/** Drag along a line: reports the 0..1 fraction under the pointer. The handle keeps its grip while the parent re-renders. */
function useDrag(enabled: boolean, onFraction: (f: number) => void) {
  const root = useRef<HTMLDivElement>(null);
  const at = (e: PointerEvent) => { const r = root.current!.getBoundingClientRect(); return clamp((e.clientX - r.left) / r.width, 0, 1); };
  const dragging = useRef(false);
  return {
    ref: root,
    onPointerDown: (e: PointerEvent<HTMLDivElement>) => {
      if (!enabled) return;
      try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ }
      dragging.current = true; e.currentTarget.classList.add("dragging"); e.preventDefault(); onFraction(at(e));
    },
    onPointerMove: (e: PointerEvent<HTMLDivElement>) => { if (dragging.current) onFraction(at(e)); },
    onPointerUp: (e: PointerEvent<HTMLDivElement>) => { dragging.current = false; e.currentTarget.classList.remove("dragging"); },
    onPointerCancel: (e: PointerEvent<HTMLDivElement>) => { dragging.current = false; e.currentTarget.classList.remove("dragging"); },
  };
}

const key = (e: KeyboardEvent): number => (e.key === "ArrowRight" || e.key === "ArrowUp" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowDown" ? -1 : 0);

/** A leg's strike on a price line, 70%..130% of spot: the other legs' strikes as faint dots, the handle filled for a bought leg and a ring for a sold one.
 *  `pct` is where it sits (for a delta leg: where that delta sits today); only a % strike can be dragged or stepped by key. */
export function StrikeLine({ pct, label, sell, ghosts, spot, sym, draggable, valueText, onPct }: {
  pct: number; sym: string; label: string; sell: boolean; ghosts: number[]; spot: number | null; draggable: boolean; valueText: string; onPct: (pct: number) => void;
}) {
  const drag = useDrag(draggable, (f) => onPct(Math.round(STRIKE_MIN + f * (STRIKE_MAX - STRIKE_MIN))));
  const ticks = []; for (let p = 70; p <= 130; p += 5) ticks.push(<span key={p} className={`tick${p === 100 ? " spot" : p % 10 === 0 ? " major" : ""}`} style={{ left: `${(p - 70) / 0.6}%` }} />);
  const at = pos(pct / 100);
  return (
    <div className="pline" ref={drag.ref} onPointerDown={drag.onPointerDown} onPointerMove={drag.onPointerMove} onPointerUp={drag.onPointerUp} onPointerCancel={drag.onPointerCancel}>
      <span className="rail" />{ticks}
      {[80, 90, 110, 120].map((p) => <span key={p} className="tl" style={{ left: `${(p - 70) / 0.6}%` }}>{p}</span>)}
      <span className="tl spot" style={{ left: "50%" }}>{spot ? `$${num(spot)}` : sym}</span>
      {ghosts.map((g, i) => <span key={i} className="ghost" style={{ left: `${pos(g / 100)}%` }} />)}
      <span className="hl" style={{ left: `${at}%` }}>{codeLine(label)}</span>
      <span className={`handle${sell ? " sell" : ""}`} role="slider" tabIndex={0} aria-label="Strike" aria-valuemin={STRIKE_MIN} aria-valuemax={STRIKE_MAX} aria-valuenow={Math.round(pct)}
        aria-valuetext={valueText} aria-readonly={!draggable || undefined} style={{ left: `${at}%` }}
        onKeyDown={(e) => { const d = key(e); if (!d || !draggable) return; e.preventDefault(); onPct(clamp(Math.round(pct) + d, STRIKE_MIN, STRIKE_MAX)); }} />
    </div>
  );
}

/** The holding: 0..100% in steps of 5, ticks at 0/25/50/75/100. */
export function CoreLine({ pct, sym, onPct }: { pct: number; sym: string; onPct: (pct: number) => void }) {
  const drag = useDrag(true, (f) => onPct(Math.round(f * 20) * 5));
  return (
    <div className="pline core" ref={drag.ref} onPointerDown={drag.onPointerDown} onPointerMove={drag.onPointerMove} onPointerUp={drag.onPointerUp} onPointerCancel={drag.onPointerCancel}>
      <span className="rail" />
      {[0, 25, 50, 75, 100].map((p) => <span key={p}><span className={`tick${p % 50 === 0 ? " major" : ""}`} style={{ left: `${p}%` }} /><span className="tl" style={{ left: `${p}%` }}>{p}%</span></span>)}
      <span className="hl" style={{ left: `${pct}%` }}>{pct}% {sym}</span>
      <span className="handle" role="slider" tabIndex={0} aria-label={`${sym} share of capital`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} style={{ left: `${pct}%` }}
        onKeyDown={(e) => { const d = key(e); if (!d) return; e.preventDefault(); onPct(clamp(pct + d * 5, 0, 100)); }} />
    </div>
  );
}
