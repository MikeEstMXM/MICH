"use client";
import type { Chip } from "@/lib/symbols";
import type { Dates } from "@/lib/compose-draft";
import { Seg } from "./Seg";

/** The period to run: the same chips as /options (an index whose data starts later relabels the ones that reach before it, `2012\u201323`), or Other dates (two date inputs inside the data; From at or after To marks the field and holds Run). */
export function PeriodBlock({ chips, period, custom, min, max, valid, onPeriod, onOpenCustom, onDates }: {
  chips: Chip[]; period: string; custom: Dates | null; min: string; max: string; valid: boolean;
  onPeriod: (id: string) => void; onOpenCustom: () => void; onDates: (d: Dates) => void;
}) {
  return (
    <section className="cmp-period field" aria-label="Period" id="period">
      <span className="label">Period</span>
      <Seg label="Period" className="period-seg" options={chips.map((p) => [p.id, p.label] as [string, string])} value={custom ? null : period} onPick={onPeriod} />
      {custom ? (
        <div className="custom-dates">
          <label className={`input${valid ? "" : " invalid"}`}><input type="date" min={min} max={max} value={custom.from} aria-label="From" onChange={(e) => onDates({ ...custom, from: e.target.value })} /></label>
          <label className={`input${valid ? "" : " invalid"}`}><input type="date" min={min} max={max} value={custom.to} aria-label="To" onChange={(e) => onDates({ ...custom, to: e.target.value })} /></label>
        </div>
      ) : <div><button type="button" className="text-btn" onClick={onOpenCustom}>Other dates</button></div>}
    </section>
  );
}
