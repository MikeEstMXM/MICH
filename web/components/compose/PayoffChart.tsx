"use client";
import { useEffect, useRef, useState, type PointerEvent } from "react";
import { domainFor, MINUS, MOVES } from "@/lib/compose-draft";
import { cls, num, pct } from "@/lib/format";
import { joinMeta } from "@/lib/meta";

const PAD_R = 52, PAD_B = 22, PAD_T = 22;
const FLAT = MOVES.map(() => 0); // before the first preview: a flat line (one array, so the tween's inputs stay the same between renders)
const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));

/** A bend on the shape: where a leg's strike is (a fraction of spot), filled for a bought leg, a ring for a sold one. Only a % strike can be dragged. */
export interface Kink { leg: number; k: number; sell: boolean; draggable: boolean }

/** The curve eased from the old shape to the new over 220 ms (the y range too), unless told not to (a drag draws directly) or the visitor
 *  prefers less motion. */
function useTween(target: number[], dom: number, instant: boolean) {
  const [now, setNow] = useState({ values: target, dom });
  const cur = useRef(now);
  useEffect(() => {
    const reduced = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (instant || reduced || typeof requestAnimationFrame !== "function") { cur.current = { values: target, dom }; setNow(cur.current); return; }
    const from = cur.current, t0 = performance.now();
    let id = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / 220), e = 1 - Math.pow(1 - k, 3);
      cur.current = { values: target.map((v, i) => (from.values[i] ?? v) + (v - (from.values[i] ?? v)) * e), dom: from.dom + (dom - from.dom) * e };
      setNow(cur.current);
      if (k < 1) id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
    return () => cancelAnimationFrame(id);
  }, [target, dom, instant]);
  return now;
}

function useSize() {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, size] as const;
}

/** The shape: profit or loss at expiry against the index's move, with its readout. Scrub across it, drag a bend (a % strike) to move that leg's strike. */
export function PayoffChart({ curve, dte, spot, sym, kinks, openLeg, onDrag, onDragEnd, label }: {
  curve: number[] | null; sym: string; dte: number; spot: number | null; kinks: Kink[]; openLeg: number | null;
  onDrag?: (leg: number, pct: number) => void; onDragEnd?: () => void; label: string;
}) {
  const [ref, { w, h }] = useSize();
  const [scrub, setScrub] = useState<number | null>(null); // SPY's move under the pointer, or null
  const [drag, setDrag] = useState<number | null>(null);
  const target = curve ?? FLAT;
  const tdom = domainFor(target);
  const { values, dom } = useTween(target, tdom, drag != null);
  const live = curve != null;

  const desk = w > 600, PAD = { r: PAD_R, b: PAD_B, t: PAD_T, l: desk ? 0 : 16 };
  const x = (m: number) => PAD.l + ((m + 0.3) / 0.6) * (w - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - (v + dom) / (2 * dom)) * (h - PAD.t - PAD.b);
  const path = (arr: number[]) => arr.map((v, i) => (i ? "L" : "M") + x(MOVES[i]).toFixed(1) + "," + y(v).toFixed(1)).join("");
  const mAt = (e: PointerEvent) => { const r = ref.current!.getBoundingClientRect(); return ((e.clientX - r.left - PAD.l) / (w - PAD.l - PAD.r)) * 0.6 - 0.3; };
  const valueAt = (m: number) => values[clamp(Math.round((m + 0.3) / 0.005), 0, 120)];

  const down = (e: PointerEvent<HTMLDivElement>) => {
    const hit = (e.target as Element).closest?.("[data-leg]") as HTMLElement | null;
    if (hit && onDrag) { try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ } setDrag(Number(hit.dataset.leg)); e.preventDefault(); }
    else if (e.pointerType !== "mouse") { try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ } setScrub(mAt(e)); }
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (drag != null) { onDrag?.(drag, Math.round((1 + mAt(e)) * 100)); return; }
    if (e.pointerType === "mouse" || e.currentTarget.hasPointerCapture(e.pointerId)) setScrub(mAt(e));
  };
  const end = () => { if (drag != null) { setDrag(null); onDragEnd?.(); } setScrub(null); };

  const y0 = y(0), top = PAD.t, bot = h - PAD.b;
  const area = path(values) + `L${x(0.3)},${y0}L${x(-0.3)},${y0}Z`;
  const nice = Math.round(dom * 100), yt = [-nice, -nice / 2, 0, nice / 2, nice];
  const xt = desk ? [-0.3, -0.2, -0.1, 0.1, 0.2, 0.3] : [-0.2, -0.1, 0.1, 0.2];
  const range: [number, number] = [Math.min(...values), Math.max(...values)];
  const open = drag ?? openLeg;
  const sm = scrub == null ? null : clamp(scrub, -0.3, 0.3);
  const gid = "cmp-pf";

  return (
    <>
      <div className="chart-top"><div className="readout">
        {sm != null ? (
          <>
            <span className="date live">{joinMeta([`${sym} ${pct(sm, 0)}`, spot ? `$${num(spot * (1 + sm))}` : ""])}</span>
            <div className="legend">
              <span className="item"><span className="swatch" /><span className="lbl">Strategy</span><span className={cls(valueAt(sm))}>{pct(valueAt(sm))}</span></span>
              <span className="item"><span className="swatch b" /><span className="lbl">{sym}</span><span className="muted">{pct(sm)}</span></span>
            </div>
          </>
        ) : (
          <>
            <span className="date">{joinMeta(["At expiry", `${dte} days`])}</span>
            <div className="legend">
              <span className="item"><span className="swatch" /><span className="lbl">Strategy</span>{live ? `${pct(range[0])} to ${pct(range[1])}` : "\u2014"}</span>
              <span className="item"><span className="swatch b" /><span className="lbl">{sym}</span></span>
            </div>
          </>
        )}
      </div></div>
      <div className="chart payoff" ref={ref} role="img" aria-label={label} onPointerDown={down} onPointerMove={move} onPointerUp={end} onPointerCancel={end}
        onPointerLeave={(e) => { if (drag == null && e.pointerType === "mouse") setScrub(null); }}>
        {w > 0 && (
          <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
            <defs>
              <clipPath id={`${gid}-u`}><rect x="0" y={top - 2} width={w} height={Math.max(0, y0 - top + 2)} /></clipPath>
              <clipPath id={`${gid}-d`}><rect x="0" y={y0} width={w} height={Math.max(0, bot - y0)} /></clipPath>
              <clipPath id={`${gid}-f`}><rect x="0" y={top - 6} width={w} height={bot - top + 12} /></clipPath>
            </defs>
            {yt.map((t) => (
              <g key={t}>
                <line className={t === 0 ? "zero" : "grid"} x1={PAD.l} x2={w - PAD.r + 8} y1={y(t / 100)} y2={y(t / 100)} />
                {(t % nice === 0 || desk) && <text className="axis" x={w - PAD.r + 12} y={y(t / 100) + 4}>{t === 0 ? "0%" : (t > 0 ? "+" : MINUS) + Math.abs(t) + "%"}</text>}
              </g>
            ))}
            <line className="spot" x1={x(0)} x2={x(0)} y1={top - 8} y2={bot} />
            {xt.map((m) => <text key={m} className="axis" x={x(m)} y={h - 4} textAnchor="middle">{(m > 0 ? "+" : MINUS) + Math.round(Math.abs(m) * 100)}%</text>)}
            <text className="axis" x={x(0)} y={h - 4} textAnchor="middle">{sym}</text>
            <g clipPath={`url(#${gid}-f)`}>
              <path className="pf-up" clipPath={`url(#${gid}-u)`} d={area} /><path className="pf-down" clipPath={`url(#${gid}-d)`} d={area} />
              <path className="l2" d={`M${x(-0.3)},${y(-0.3)}L${x(0.3)},${y(0.3)}`} />
              <path className="l1" d={path(values)} />
            </g>
            {kinks.filter((k) => k.leg === open && k.k - 1 >= -0.3 && k.k - 1 <= 0.3).map((k) => (
              <g key={`l${k.leg}`}>
                <line className="kink-line" x1={x(k.k - 1)} x2={x(k.k - 1)} y1={top - 4} y2={bot} />
                <text className="kink-lbl" x={x(k.k - 1)} y={top - 8} textAnchor="middle">{Math.round(k.k * 100)}%</text>
              </g>
            ))}
            {sm != null && (
              <g>
                <line className="cursor" x1={x(sm)} x2={x(sm)} y1={top} y2={bot} />
                <circle className="dot2" r="4" cx={x(sm)} cy={y(clamp(sm, -dom, dom))} />
                <circle className="dot1" r="5" cx={x(sm)} cy={y(clamp(valueAt(sm), -dom, dom))} />
              </g>
            )}
            {live && kinks.filter((k) => k.k - 1 >= -0.3 && k.k - 1 <= 0.3).map((k) => {
              const m = k.k - 1, v = valueAt(m);
              return (
                <g key={k.leg}>
                  <circle className={`kink${k.sell ? " sell" : ""}`} r={k.leg === open ? 6.5 : 4.5} cx={x(m)} cy={y(clamp(v, -dom, dom))} />
                  {k.draggable && <circle className="kink-hit" data-leg={k.leg} r="22" cx={x(m)} cy={y(clamp(v, -dom, dom))} />}
                </g>
              );
            })}
          </svg>
        )}
      </div>
    </>
  );
}
