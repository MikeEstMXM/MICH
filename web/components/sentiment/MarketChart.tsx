"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Market } from "@/lib/sentiment";
import { average, axisLabel, day, decimals, niceStep, price, quarterTicks } from "@/lib/sentiment";
import { joinMeta } from "@/lib/meta";

const R = 56, B = 22, T = 6; // room for the price labels on the right, the month labels below, a little above

/** A market's year: the closes, the 20-day and the 50-day average (the trend's own definition, drawn), a dot on the last close. The readout above
 *  shows the date and the three values; drag across the chart (or use the arrow keys) to read another day. */
export function MarketChart({ m }: { m: Market }) {
  const { dates, close } = m.chart;
  const n = close.length;
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [cursor, setCursor] = useState<number | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const a20 = useMemo(() => average(close, 20), [close]);
  const a50 = useMemo(() => average(close, 50), [close]);
  const dp = useMemo(() => decimals(close), [close]);
  const { w, h } = size;
  const geom = useMemo(() => {
    if (!w || !h || n < 2) return null;
    const vals = [...close, ...a20, ...a50].filter((v): v is number => v != null);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = (hi - lo) * 0.06 || 1;
    lo -= pad; hi += pad;
    const x = (i: number) => (i / (n - 1)) * (w - R);
    const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (h - B - T);
    const path = (arr: (number | null)[]) => {
      let d = "", on = false;
      arr.forEach((v, i) => { if (v == null) { on = false; return; } d += (on ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); on = true; });
      return d;
    };
    const step = niceStep(lo, hi), ys: number[] = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ys.push(v);
    return { x, y, ys, step, p1: path(close), p20: path(a20), p50: path(a50), xs: quarterTicks(dates) };
  }, [w, h, n, close, a20, a50, dates]);

  if (n < 2) return null;
  const k = Math.min(cursor ?? n - 1, n - 1);
  const at = (e: React.PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const f = (e.clientX - r.left) / (r.width - R);
    return Number.isFinite(f) ? Math.round(Math.min(1, Math.max(0, f)) * (n - 1)) : n - 1;
  };
  const scrub = {
    onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => { try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ } setCursor(at(e)); },
    onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => { if (e.pointerType === "mouse" || e.currentTarget.hasPointerCapture(e.pointerId)) setCursor(at(e)); },
    onBlur: () => setCursor(null),
    onPointerUp: () => setCursor(null), onPointerCancel: () => setCursor(null),
    onPointerLeave: (e: React.PointerEvent<HTMLDivElement>) => { if (e.pointerType === "mouse") setCursor(null); },
    onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key === "ArrowLeft") setCursor(Math.max(0, k - 1));
      else if (e.key === "ArrowRight") setCursor(Math.min(n - 1, k + 1));
      else if (e.key === "Escape") setCursor(null);
      else return;
      e.preventDefault();
    },
  };
  const val = (v: number | null) => (v == null ? "\u2014" : price(v, dp));
  return (
    <>
      <div className="chart-top">
        <div className="readout">
          <span className={`date${cursor != null ? " live" : ""}`}>{joinMeta(["Close", day(dates[k], true)])}</span>
          <div className="legend">
            <span className="item"><span className="swatch" /><span className="lbl">Close</span>{val(close[k])}</span>
            <span className="item"><span className="swatch b" /><span className="lbl">20-day</span>{val(a20[k])}</span>
            <span className="item"><span className="swatch b dash" /><span className="lbl">50-day</span>{val(a50[k])}</span>
          </div>
        </div>
      </div>
      <div className="chart sent" ref={ref} role="img" aria-label={`${m.name}: closes for the last year with the 20-day and 50-day averages`} tabIndex={0} {...scrub}>
        {geom && (
          <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
            {geom.ys.map((v) => (
              <g key={v}>
                <line className="grid" x1={0} x2={w - R} y1={geom.y(v)} y2={geom.y(v)} />
                <text className="axis" x={w - R + 8} y={geom.y(v) + 4}>{axisLabel(v, geom.step)}</text>
              </g>
            ))}
            {geom.xs.map(([i, l]) => <text key={i} className="axis" x={geom.x(i)} y={h - 4} textAnchor="middle">{l}</text>)}
            <path className="l2 ma50" d={geom.p50} />
            <path className="l2" d={geom.p20} />
            <path className="l1" d={geom.p1} />
            {cursor != null && <line className="cursor" x1={geom.x(k)} x2={geom.x(k)} y1={T} y2={h - B} />}
            <circle className="dot1" cx={geom.x(k)} cy={geom.y(close[k])} r="4" />
          </svg>
        )}
      </div>
    </>
  );
}
