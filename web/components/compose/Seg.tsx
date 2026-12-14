import type { ReactNode } from "react";

/** A segmented control of radios (`.seg`): one value of a few, always visible. `disabled` values stay shown but cannot be picked. */
export function Seg<T extends string | number>({ label, options, value, onPick, className = "", disabled = [] }: {
  label: string; options: [T, ReactNode][]; value: T | null; onPick: (v: T) => void; className?: string; disabled?: T[];
}) {
  return (
    <div className={`seg ${className}`.trim()} role="radiogroup" aria-label={label}>
      {options.map(([v, text]) => (
        <button key={String(v)} type="button" role="radio" aria-checked={v === value} disabled={disabled.includes(v)} onClick={() => onPick(v)}>{text}</button>
      ))}
    </div>
  );
}
