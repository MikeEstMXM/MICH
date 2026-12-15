"use client";
import type { Preview, Template } from "@/lib/compose";
import { MOVES } from "@/lib/compose-draft";
import { codeLine } from "@/lib/meta";
import { Icon } from "../Icon";

const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));

/** A template's shape at thumbnail size: the zero line, the index's diagonal, the strategy's line, clipped at +-20%. */
function Thumb({ curve }: { curve: number[] | null }) {
  const W = 96, H = 40, d = 0.2;
  const x = (i: number) => (i / (MOVES.length - 1)) * W, y = (v: number) => H / 2 - (clamp(v, -d, d) / d) * (H / 2 - 3);
  return (
    <svg className="thumb" viewBox={`0 0 ${W} ${H}`} aria-hidden="true">
      <line className="z" x1="0" x2={W} y1={H / 2} y2={H / 2} />
      <path className="s" d={`M0,${y(-0.3)}L${W},${y(0.3)}`} />
      {curve && <path className="l" d={curve.map((v, i) => (i ? "L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1)).join("")} />}
    </svg>
  );
}

/** Start from: one row per template, each with its code line and its shape. Desktop: hovering or focusing a row previews it on the right. */
export function StartFrom({ templates, previews, sym, hover, onHover, onPick, canKeep, onKeep }: {
  sym: string; templates: Template[]; previews: Record<string, Preview | undefined>; hover: string | null; onHover: (id: string) => void; onPick: (t: Template) => void;
  canKeep: boolean; onKeep: () => void;
}) {
  return (
    <section className="tmpl" aria-label="Start from">
      <div className="strat-cols"><span>Start from</span><span /></div>
      <ul className="strat-list">
        {templates.map((t) => {
          const p = previews[t.id];
          return (
            <li key={t.id}>
              <button type="button" className="strat-row" data-preview={t.id === hover} onClick={() => onPick(t)} onPointerEnter={() => onHover(t.id)} onFocus={() => onHover(t.id)}>
                <span className="who"><span className="nm">{t.label}</span><span className="code">{p ? codeLine(p.code_line) : t.id === "blank" ? sym : "\u00a0"}</span></span>
                <Thumb curve={p ? p.curve.map((c) => c.pnl) : null} />
              </button>
            </li>
          );
        })}
      </ul>
      {canKeep && <button type="button" className="text-btn back" onClick={onKeep}><Icon name="nav-arrow-left" size={16} />Keep editing</button>}
    </section>
  );
}
