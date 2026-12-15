"use client";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import type { RunEvent } from "@/lib/types";
import { fdm, fdShort, num, pctU } from "@/lib/format";

/** Equity + drawdown charts, hand-rolled SVG ported from the design mock (see docs/decisions.md for why not uPlot).
 *  Both charts share one cursor index; the readout above shows its values so a finger never covers them. */

const PAD = { r: 56, b: 22, t: 8, l: 16 };

function useWidth() {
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

function niceTicks(lo: number, hi: number, log: boolean): number[] {
  if (log) {
    const out: number[] = [];
    for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++)
      for (const m of [1, 2, 5]) { const v = m * 10 ** e; if (v >= lo * 0.97 && v <= hi * 1.03) out.push(v); }
    return out.length > 5 ? out.filter((_, i) => i % 2 === 0) : out;
  }
  const span = hi - lo || 1, raw = span / 4, mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw)!;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

const money = (t: number) => (t >= 1000 ? "$" + num(t / 1000, 1) + "k" : "$" + num(t));

function useScrub(n: number, w: number, cursor: number | null, setCursor: (i: number | null) => void) {
  const at = (e: React.PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    return Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - PAD.l) / (w - PAD.l - PAD.r)) * (n - 1))));
  };
  return {
    onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => { try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* ignore */ } setCursor(at(e)); },
    onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => { if (e.pointerType === "mouse" || e.currentTarget.hasPointerCapture(e.pointerId)) setCursor(at(e)); },
    onPointerUp: () => setCursor(null), onPointerCancel: () => setCursor(null),
    onPointerLeave: (e: React.PointerEvent<HTMLDivElement>) => { if (e.pointerType === "mouse") setCursor(null); },
    // keyboard: left/right move the cursor one session at a time, Escape returns to the end values
    onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
      const here = cursor ?? n - 1;
      if (e.key === "ArrowLeft") setCursor(Math.max(0, here - 1));
      else if (e.key === "ArrowRight") setCursor(Math.min(n - 1, here + 1));
      else if (e.key === "Escape") setCursor(null);
      else return;
      e.preventDefault();
    },
  };
}

export interface ChartData { dates: string[]; portfolio: number[]; benchmark: number[]; drawdown: number[]; benchmarkDrawdown?: number[]; troughDate: string; events: RunEvent[]; overlay?: number[]; overlayDrawdown?: number[] }

export function EquityChart({ data, log, cursor, setCursor, label }: {
  data: ChartData; log: boolean; cursor: number | null; setCursor: (i: number | null) => void; label: string;
}) {
  const [ref, { w, h }] = useWidth();
  const gid = useId().replace(/:/g, "");
  const n = data.dates.length;
  const geom = useMemo(() => {
    if (!w || !h) return null;
    const all = data.portfolio.concat(data.benchmark, data.overlay ?? []);
    const lo = Math.min(...all), hi = Math.max(...all);
    const tf = log ? Math.log : (v: number) => v;
    const tlo = tf(lo * 0.97), thi = tf(hi * 1.03);
    const x = (i: number) => PAD.l + (i / (n - 1)) * (w - PAD.l - PAD.r);
    const y = (v: number) => PAD.t + (1 - (tf(v) - tlo) / (thi - tlo)) * (h - PAD.t - PAD.b);
    const path = (arr: number[]) => arr.map((v, i) => (i ? "L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1)).join("");
    const years: number[] = [];
    for (let i = 1; i < n; i++) if (data.dates[i].slice(0, 4) !== data.dates[i - 1].slice(0, 4)) years.push(i);
    let xt: [number, string][];
    if (years.length >= 2) xt = years.filter((_, k) => years.length < 7 || k % 2 === 0).map((i) => [i, data.dates[i].slice(0, 4)]);
    else {
      const months: number[] = [];
      for (let i = 1; i < n; i++) if (data.dates[i].slice(5, 7) !== data.dates[i - 1].slice(5, 7)) months.push(i);
      const step = Math.max(1, Math.ceil(months.length / 4));
      xt = months.filter((_, k) => k % step === 0).map((i) => [i, fdShort(data.dates[i]).split(" ")[0]]);
    }
    const evIdx = data.events.filter((e) => e.kind === "delisting").map((e) => data.dates.indexOf(e.date)).filter((i) => i > 0);
    return { x, y, pp: path(data.portfolio), pb: path(data.benchmark), po: data.overlay ? path(data.overlay) : null, ticks: niceTicks(lo, hi, log), xt, evIdx };
  }, [data, log, w, h, n]);

  const scrub = useScrub(n, w, cursor, setCursor);
  return (
    <div className="chart" ref={ref} role="img" aria-label={label} {...scrub} tabIndex={0}>
      {geom && (
        <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
          <defs>
            <linearGradient id={gid} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stopColor="var(--data-1)" stopOpacity=".16" />
              <stop offset="1" stopColor="var(--data-1)" stopOpacity="0" />
            </linearGradient>
          </defs>
          {geom.ticks.map((t) => (
            <g key={t}>
              <line className="grid" x1={PAD.l} x2={w - PAD.r + 8} y1={geom.y(t)} y2={geom.y(t)} />
              <text className="axis" x={w - PAD.r + 12} y={geom.y(t) + 4}>{money(t)}</text>
            </g>
          ))}
          {geom.xt.map(([i, l]) => <text key={i} className="axis" x={geom.x(i)} y={h - 4} textAnchor="middle">{l}</text>)}
          {geom.evIdx.map((i) => (
            <g key={i}>
              <line className="ev-line" x1={geom.x(i)} x2={geom.x(i)} y1={PAD.t} y2={h - PAD.b} />
              <path className="ev" d={`M${geom.x(i) - 5},${h - PAD.b} l5,-8 l5,8z`} />
            </g>
          ))}
          <path d={`${geom.pp}L${geom.x(n - 1)},${h - PAD.b}L${geom.x(0)},${h - PAD.b}Z`} fill={`url(#${gid})`} />
          <path className="l2" d={geom.pb} />
          {geom.po && <path className="l3" d={geom.po} />}
          <path className="l1" d={geom.pp} />
          {cursor != null && (
            <g>
              <line className="cursor" x1={geom.x(cursor)} x2={geom.x(cursor)} y1={PAD.t} y2={h - PAD.b} />
              <circle className="dot2" r="4" cx={geom.x(cursor)} cy={geom.y(data.benchmark[cursor])} />
              <circle className="dot1" r="5" cx={geom.x(cursor)} cy={geom.y(data.portfolio[cursor])} />
            </g>
          )}
        </svg>
      )}
    </div>
  );
}

export function DrawdownChart({ data, cursor, setCursor }: { data: ChartData; cursor: number | null; setCursor: (i: number | null) => void }) {
  const [ref, { w, h }] = useWidth();
  const n = data.dates.length;
  const geom = useMemo(() => {
    if (!w || !h) return null;
    const dmin = Math.min(...data.drawdown, ...(data.benchmarkDrawdown ?? []), ...(data.overlayDrawdown ?? []), -0.05);
    const x = (i: number) => PAD.l + (i / (n - 1)) * (w - PAD.l - PAD.r);
    const y = (v: number) => 4 + (v / dmin) * (h - 4 - PAD.b);
    const line = (arr: number[]) => arr.map((v, i) => (i ? "L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1)).join("");
    const d = line(data.drawdown), db = data.benchmarkDrawdown ? line(data.benchmarkDrawdown) : null, dc = data.overlayDrawdown ? line(data.overlayDrawdown) : null;
    const ticks = [0, dmin / 2, dmin].map((v) => Math.round(v * 20) / 20);
    return { x, y, d, db, dc, ticks, trough: data.dates.indexOf(data.troughDate) };
  }, [data, w, h, n]);
  const scrub = useScrub(n, w, cursor, setCursor);
  return (
    <div className="chart dd" ref={ref} role="img" aria-label="Drawdown from the previous high" {...scrub} tabIndex={0}>
      {geom && (
        <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
          {geom.ticks.map((t) => (
            <g key={t}>
              <line className={t === 0 ? "zero" : "grid"} x1={PAD.l} x2={w - PAD.r + 8} y1={geom.y(t)} y2={geom.y(t)} />
              <text className="axis" x={w - PAD.r + 12} y={geom.y(t) + 4}>{t === 0 ? "0%" : pctU(t, 0)}</text>
            </g>
          ))}
          <path className="dd-area" d={`${geom.d}L${geom.x(n - 1)},${geom.y(0)}L${geom.x(0)},${geom.y(0)}Z`} />
          {geom.db && <path className="dd-bench" d={geom.db} />}
          {geom.dc && <path className="dd-cmp" d={geom.dc} />}
          <path className="dd-line" d={geom.d} />
          {geom.trough >= 0 && <circle className="dd-mark" cx={geom.x(geom.trough)} cy={geom.y(data.drawdown[geom.trough])} r="3.5" />}
          {cursor != null && (
            <g>
              <line className="cursor" x1={geom.x(cursor)} x2={geom.x(cursor)} y1={4} y2={h - PAD.b} />
              <circle className="dot1" r="4" style={{ fill: "var(--negative)" }} cx={geom.x(cursor)} cy={geom.y(data.drawdown[cursor])} />
            </g>
          )}
        </svg>
      )}
    </div>
  );
}

export interface PaperChartData { dates: string[]; nav: number[]; spy: number[]; allocated: number }

/** Growth since a paper book started: the strategy and SPY (scaled to the allocation), a dashed line at the allocation, a dot on
 *  the last point, Mondays on the x axis. Same scrub as the backtest chart; no Lin/Log, no drawdown. */
export function PaperChart({ data, cursor, setCursor, label }: { data: PaperChartData; cursor: number | null; setCursor: (i: number | null) => void; label: string }) {
  const [ref, { w, h }] = useWidth();
  const gid = useId().replace(/:/g, "");
  const n = data.dates.length;
  const geom = useMemo(() => {
    if (!w || !h || n < 2) return null;
    const all = [...data.nav, ...data.spy, data.allocated];
    const lo = Math.min(...all), hi = Math.max(...all), pad = (hi - lo) * 0.08 || 500;
    const tlo = lo - pad, thi = hi + pad;
    const x = (i: number) => PAD.l + (i / (n - 1)) * (w - PAD.l - PAD.r);
    const y = (v: number) => PAD.t + (1 - (v - tlo) / (thi - tlo)) * (h - PAD.t - PAD.b);
    const path = (arr: number[]) => arr.map((v, i) => (i ? "L" : "M") + x(i).toFixed(1) + "," + y(v).toFixed(1)).join("");
    const raw = (thi - tlo) / 3, mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw)!;
    const yt: number[] = [];
    for (let v = Math.ceil(tlo / step) * step; v <= thi; v += step) yt.push(v);
    let xt: [number, string][] = data.dates.map((d, i) => [i, d] as [number, string])
      .filter(([, d]) => new Date(d + "T00:00:00Z").getUTCDay() === 1).map(([i, d]) => [i, fdm(d)]);
    if (xt.length > 5) xt = xt.filter((_, k) => k % 2 === 0);
    if (!xt.length) xt = [[0, fdm(data.dates[0])], [n - 1, fdm(data.dates[n - 1])]];
    return { x, y, yt, xt, pn: path(data.nav), ps: path(data.spy), base: y(data.allocated) };
  }, [data, w, h, n]);
  const scrub = useScrub(n, w, cursor, setCursor);
  const money = (t: number) => "$" + (t / 1000).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "k";
  return (
    <div className="chart paper" ref={ref} role="img" aria-label={label} {...scrub} tabIndex={0}>
      {geom && (
        <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
          <defs>
            <linearGradient id={gid} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stopColor="var(--data-1)" stopOpacity=".16" />
              <stop offset="1" stopColor="var(--data-1)" stopOpacity="0" />
            </linearGradient>
          </defs>
          {geom.yt.map((t) => (
            <g key={t}>
              <line className="grid" x1={PAD.l} x2={w - PAD.r + 8} y1={geom.y(t)} y2={geom.y(t)} />
              <text className="axis" x={w - PAD.r + 12} y={geom.y(t) + 4}>{money(t)}</text>
            </g>
          ))}
          <line className="zero" x1={PAD.l} x2={w - PAD.r + 8} y1={geom.base} y2={geom.base} strokeDasharray="2 3" />
          {geom.xt.map(([i, l]) => <text key={i} className="axis" x={geom.x(i)} y={h - 4} textAnchor="middle">{l}</text>)}
          <path d={`${geom.pn}L${geom.x(n - 1)},${h - PAD.b}L${geom.x(0)},${h - PAD.b}Z`} fill={`url(#${gid})`} />
          <path className="l2" d={geom.ps} />
          <path className="l1" d={geom.pn} />
          {cursor != null ? (
            <g>
              <line className="cursor" x1={geom.x(cursor)} x2={geom.x(cursor)} y1={PAD.t} y2={h - PAD.b} />
              <circle className="dot2" r="4" cx={geom.x(cursor)} cy={geom.y(data.spy[cursor])} />
              <circle className="dot1" r="5" cx={geom.x(cursor)} cy={geom.y(data.nav[cursor])} />
            </g>
          ) : <circle className="dot1" r="4" cx={geom.x(n - 1)} cy={geom.y(data.nav[n - 1])} />}
        </svg>
      )}
    </div>
  );
}
