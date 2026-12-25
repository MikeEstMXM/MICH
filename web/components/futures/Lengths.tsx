"use client";
import { useEffect, useId, useRef } from "react";
import { joinMeta } from "@/lib/meta";
import { limits, position, presetsFor, setLength, SLIDER_MAX, valueAt, type Lengths, type Tally } from "@/lib/futures-trend";
import { Icon } from "../Icon";

type Change = (next: (cur: Lengths) => Lengths) => void;
const KEYS: Record<string, number> = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageDown: -10, PageUp: 10 };

/** A stepper: one day on a tap, repeating every 60 ms once held for 400 ms. */
function Stepper({ label, dir, disabled, onStep }: { label: string; dir: 1 | -1; disabled: boolean; onStep: () => void }) {
  const t1 = useRef<ReturnType<typeof setTimeout>>(undefined), t2 = useRef<ReturnType<typeof setInterval>>(undefined);
  const step = useRef(onStep);
  step.current = onStep;
  const stop = () => { clearTimeout(t1.current); clearInterval(t2.current); };
  useEffect(() => stop, []);
  useEffect(() => { if (disabled) stop(); }, [disabled]);
  return (
    <button type="button" className="icon-btn" aria-label={label} disabled={disabled}
      onPointerDown={(e) => { e.preventDefault(); step.current(); t1.current = setTimeout(() => { t2.current = setInterval(() => step.current(), 60); }, 400); }}
      onPointerUp={stop} onPointerLeave={stop} onPointerCancel={stop}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); step.current(); } }}>
      <Icon name={dir < 0 ? "minus" : "plus"} />
    </button>
  );
}

/** The two lengths of the Trend view: a slider and two steppers for each (the two are stacked, never one track with two thumbs), the presets that fit, and the
 *  tally. Every change reaches every row at once: this holds no state of its own, so a drag keeps its thumb while the numbers around it move. */
export function Lengths({ lengths, max, tally, onChange }: { lengths: Lengths; max: number; tally: Tally; onChange: Change }) {
  const uid = useId();
  const one = (k: "s" | "l", label: string) => {
    const v = lengths[k], { lo, hi } = limits(lengths, k, max);
    const vis = position(v, max) / 10;
    const lim = position(k === "s" ? lengths.l - 1 : lengths.s + 1, max) / 10;
    const set = (n: number) => onChange((cur) => setLength(cur, k, n, max));
    const by = (d: number) => onChange((cur) => setLength(cur, k, cur[k] + d, max));
    return (
      <div className="len" data-k={k}>
        <span className="len-lbl" id={`${uid}-${k}`}>{label}</span>
        <span className="len-val">
          <Stepper label={`${label}: one day shorter`} dir={-1} disabled={v <= lo} onStep={() => by(-1)} />
          <output aria-live="off"><b>{v}</b> days</output>
          <Stepper label={`${label}: one day longer`} dir={1} disabled={v >= hi} onStep={() => by(1)} />
        </span>
        <input type="range" className="len-range" min={0} max={SLIDER_MAX} step={1} value={position(v, max)} aria-labelledby={`${uid}-${k}`} aria-valuetext={`${v} days`}
          style={{ "--v": `${vis}%`, "--lim": `${lim}%` } as React.CSSProperties}
          onChange={(e) => set(valueAt(Number(e.target.value), max))}
          onKeyDown={(e) => {
            if (e.key in KEYS) { e.preventDefault(); by(KEYS[e.key]); }
            else if (e.key === "Home") { e.preventDefault(); set(lo); }
            else if (e.key === "End") { e.preventDefault(); set(hi); }
          }} />
      </div>
    );
  };
  return (
    <div className="lengths">
      {one("s", "Short average")}
      {one("l", "Long average")}
      <div className="len-foot">
        <div className="seg small presets" role="group" aria-label="Lengths">
          {presetsFor(max).map(([s, l]) => (
            <button key={`${s},${l}`} type="button" aria-pressed={lengths.s === s && lengths.l === l} onClick={() => onChange(() => ({ s, l }))}>{s}/{l}</button>
          ))}
        </div>
        <span className="len-tally">{joinMeta([`${tally.up} up`, `${tally.flat} flat`, `${tally.down} down`])}</span>
      </div>
    </div>
  );
}
