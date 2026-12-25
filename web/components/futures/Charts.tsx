"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { gridlines, niceStep, xTicks, yLabel, curveLabels, monthIndex } from "@/lib/futures-chart";
import { day, month, price } from "@/lib/futures";
import { joinMeta } from "@/lib/meta";

const R = 60, B = 22, T = 8; // room for the price labels on the right, the date labels below, a little above

export interface Line { v: (number | null)[]; cls?: string }

/** The element's own size, kept up to date (the chart is drawn at its pixel size, so lines and labels never stretch). */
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

/** The closes of one series (and, on Trend, its two averages) with a readout above: the date under the cursor and each value. Drag along the chart, or use
 *  the arrow keys, to read another day. At 45 closes or fewer every close also gets a dot, so a short series reads as data and not as a broken line. */
export function LineChart({ dates, lines, dp, label, readout, trend = false }: {
  dates: string[]; lines: Line[]; dp: number; label: string; readout: (k: number, live: boolean) => React.ReactNode; trend?: boolean;
}) {
  const n = dates.length;
  const [ref, { w, h }] = useSize();
  const [cursor, setCursor] = useState<number | null>(null);
  const main = lines[0].v;
  const geom = useMemo(() => {
    if (!w || !h || n < 2) return null;
    const vals = lines.flatMap((l) => l.v).filter((v): v is number => v != null);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (hi - lo <= Math.abs(hi) * 1e-9) { const p = Math.abs(hi) * 0.01 || 1; lo -= p; hi += p; }     // a flat series, or one that differs by float noise only
    const pad = (hi - lo) * 0.08;
    lo -= pad; hi += pad;
    const x = (i: number) => (i / (n - 1)) * (w - R - 8) + 4;
    const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (h - B - T);
    const path = (arr: (number | null)[]) => {
      let d = "", on = false;
      arr.forEach((v, i) => { if (v == null) { on = false; return; } d += (on ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); on = true; });
      return d;
    };
    const step = niceStep(hi - lo, 3);
    return { x, y, step, ys: gridlines(lo, hi, step), xs: xTicks(dates, w - R), paths: lines.map((l) => path(l.v)) };
  }, [w, h, n, lines, dates]);

  if (n < 2) return null;
  const k = Math.min(cursor ?? n - 1, n - 1);
  const at = (e: React.PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const f = (e.clientX - r.left - 4) / (r.width - R - 8);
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
  const order = [...lines.keys()].slice(1).reverse();   // the averages under the close
  return (
    <>
      {readout(k, cursor != null)}
      <div className={`chart fut${trend ? " trend" : ""}`} ref={ref} role="img" aria-label={label} tabIndex={0} {...scrub}>
        {geom && (
          <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
            {geom.ys.map((v) => (
              <g key={v}>
                <line className="grid" x1={0} x2={w - R} y1={geom.y(v)} y2={geom.y(v)} />
                <text className="axis" x={w - R + 8} y={geom.y(v) + 4}>{yLabel(v, dp, geom.step)}</text>
              </g>
            ))}
            {geom.xs.map(([i, l]) => <text key={i} className="axis" x={geom.x(i)} y={h - 4} textAnchor="middle">{l}</text>)}
            {order.map((i) => <path key={i} className={lines[i].cls ?? "l2"} d={geom.paths[i]} />)}
            <path className="l1" d={geom.paths[0]} />
            {n <= 45 && main.map((v, i) => (v == null ? null : <circle key={i} className="pt" cx={geom.x(i)} cy={geom.y(v)} r={2.25} />))}
            {cursor != null && <line className="cursor" x1={geom.x(k)} x2={geom.x(k)} y1={T} y2={h - B} />}
            {main[k] != null && <circle className="dot1" cx={geom.x(k)} cy={geom.y(main[k] as number)} r={4} />}
          </svg>
        )}
      </div>
    </>
  );
}

/** The date line and legend over a chart. A legend item has a swatch of its own kind: none given = the close's line, "b" = an average, "b dash" = the dashed one,
 *  null = no swatch (the "From" date). */
export function Readout({ date, items, live = false }: { date: React.ReactNode; items: { label: string; value: string; swatch?: string | null }[]; live?: boolean }) {
  return (
    <div className="readout">
      <span className={`date${live ? " live" : ""}`}>{date}</span>
      <span className="legend">
        {items.map((it) => (
          <span key={it.label} className={`item${it.swatch === null ? " span" : ""}`}>
            {it.swatch !== null && <span className={`swatch${it.swatch ? " " + it.swatch : ""}`} />}
            <span className="lbl">{it.label}</span>{it.value}
          </span>
        ))}
      </span>
    </div>
  );
}

/** Price by expiry: x is time to expiry (true spacing), y the price. Today's prices, and the same contracts 20 sessions earlier, dashed. The chosen expiry
 *  is the big dot; hover or drag reads another one, a tap chooses it. */
export function CurveChart({ name, expiries, curve, chosen, dp, onChoose }: {
  name: string; expiries: { contract: string; expiry: string; price: number }[];
  curve: { dates: string[]; contracts: Record<string, (number | null)[]> }; chosen: string; dp: number; onChoose: (contract: string) => void;
}) {
  const [ref, { w, h }] = useSize();
  const [hover, setHover] = useState<number | null>(null);
  const ex = expiries;
  const cd = curve.dates, back = cd.length - 1 - 20;
  const earlier = useMemo(() => (back >= 0 ? ex.map((x) => (curve.contracts[x.contract] ?? [])[back] ?? null) : ex.map(() => null)), [ex, curve, back]);
  const showEarlier = earlier.filter((v) => v != null).length >= 2;
  const sel = Math.max(0, ex.findIndex((x) => x.contract === chosen));
  const h0 = Math.min(hover ?? sel, ex.length - 1);
  const geom = useMemo(() => {
    if (!w || !h) return null;
    const x0 = monthIndex(ex[0].expiry), x1 = monthIndex(ex[ex.length - 1].expiry);
    const vals = ex.map((x) => x.price).concat(showEarlier ? earlier.filter((v): v is number => v != null) : []);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (hi === lo) { lo -= Math.abs(hi) * 0.01 || 1; hi += Math.abs(hi) * 0.01 || 1; }
    const pad = (hi - lo) * 0.1;
    lo -= pad; hi += pad;
    const x = (ym: string) => 24 + ((monthIndex(ym) - x0) / Math.max(1, x1 - x0)) * (w - R - 36);
    const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (h - B - T);
    const step = niceStep(hi - lo, 3);
    const path = (arr: (number | null)[]) => arr.map((v, i) => (v == null ? null : [x(ex[i].expiry), y(v)])).filter((p): p is number[] => !!p)
      .map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join("");
    return { x, y, step, ys: gridlines(lo, hi, step), xl: curveLabels(ex.map((e) => e.expiry), w - R), today: path(ex.map((e) => e.price)), before: path(earlier) };
  }, [w, h, ex, earlier, showEarlier]);
  const near = (cx: number) => {
    if (!geom) return 0;
    let best = 0, bd = Infinity;
    ex.forEach((x, i) => { const d = Math.abs(geom.x(x.expiry) - cx); if (d < bd) { bd = d; best = i; } });
    return best;
  };
  const rel = (e: React.PointerEvent<HTMLDivElement> | React.MouseEvent<HTMLDivElement>) => e.clientX - e.currentTarget.getBoundingClientRect().left;
  const hx = ex[h0];
  return (
    <>
      <div className="readout">
        <span className="date">{joinMeta([month(hx.expiry), hx.contract])}</span>
        <span className="legend">
          <span className="item"><span className="swatch" /><span className="lbl">{day(cd[cd.length - 1])}</span>{price(hx.price, dp)}</span>
          {showEarlier && <span className="item"><span className="swatch b dash" /><span className="lbl">{day(cd[back])}</span>{price(earlier[h0], dp)}</span>}
        </span>
      </div>
      <div className="chart curve" ref={ref} role="img" aria-label={`${name}: price of each expiry`}
        onPointerMove={(e) => setHover(near(rel(e)))} onPointerLeave={() => setHover(null)} onClick={(e) => onChoose(ex[near(rel(e))].contract)}>
        {geom && (
          <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
            {geom.ys.map((v) => (
              <g key={v}>
                <line className="grid" x1={0} x2={w - R} y1={geom.y(v)} y2={geom.y(v)} />
                <text className="axis" x={w - R + 8} y={geom.y(v) + 4}>{yLabel(v, dp, geom.step)}</text>
              </g>
            ))}
            {geom.xl.map(([ym, l]) => <text key={ym} className="axis" x={geom.x(ym)} y={h - 4} textAnchor="middle">{l}</text>)}
            {showEarlier && <path className="l2 ma50" d={geom.before} />}
            <path className="l1 thin" d={geom.today} />
            {ex.map((x, i) => <circle key={x.contract} className={i === h0 ? "dot1" : "pt"} cx={geom.x(x.expiry)} cy={geom.y(x.price)} r={i === h0 ? 4.5 : ex.length > 30 ? 2 : 3} />)}
          </svg>
        )}
      </div>
    </>
  );
}
