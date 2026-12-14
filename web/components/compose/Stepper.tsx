"use client";
import { useEffect, useState } from "react";
import { Icon } from "../Icon";

const places = (step: number) => (String(step).split(".")[1] ?? "").length;

/** `\u2212 value +` in one input frame. The value is typeable (a decimal keyboard on phones): it is taken when the field loses focus or on Enter,
 *  and the parent decides what it becomes (it clamps), so what shows is always what the spec holds. */
export function Stepper({ value, unit, min, max, step = 1, label, onChange }: {
  value: number; unit: string; min: number; max: number; step?: number; label: string; onChange: (v: number) => void;
}) {
  const dp = places(step);
  // 1, 0.4, 1.5: no trailing zeros; two places (a delta) always read 0.25 / 0.30
  const text = (v: number) => (dp >= 2 ? v.toFixed(dp) : String(Math.round(v * 10 ** dp) / 10 ** dp));
  const [typed, setTyped] = useState<string | null>(null); // null = not being typed in: show the value
  useEffect(() => setTyped(null), [value]);
  const bump = (d: number) => onChange(Math.min(max, Math.max(min, Math.round((value + d * step) / step) * step)));
  const take = () => {
    if (typed == null) return;
    const v = parseFloat(typed.replace(",", "."));
    setTyped(null);
    if (Number.isFinite(v)) onChange(v);
  };
  return (
    <div className="stepper" role="group" aria-label={label}>
      <button type="button" aria-label="Less" disabled={value <= min + 1e-9} onClick={() => bump(-1)}><Icon name="minus" /></button>
      <span className="v">
        <input inputMode="decimal" aria-label={label} value={typed ?? text(value)} onChange={(e) => setTyped(e.target.value)} onBlur={take}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); take(); } }} />
        <span className={`u${unit.startsWith("%") ? " pc" : ""}`}>{unit}</span>
      </span>
      <button type="button" aria-label="More" disabled={value >= max - 1e-9} onClick={() => bump(1)}><Icon name="plus" /></button>
    </div>
  );
}
