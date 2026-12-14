"use client";
import { useEffect, useRef, type ReactNode } from "react";

/** The inline confirm step of Stop and Re-initialise: what will happen, the commit button (takes focus), Cancel. Esc cancels.
 *  The commit button keeps its fill and shows a spinner while it works. */
export function ConfirmPanel({ label, what, confirm, busyLabel, busy, error, className, onConfirm, onCancel }: {
  label: string; what: ReactNode; confirm: string; busyLabel: string; busy: boolean; error?: string; className?: string;
  onConfirm: () => void; onCancel: () => void;
}) {
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (!busy) btn.current?.focus(); }, [busy]); // on open, and again when a failed command frees the button
  return (
    <div className={`confirm-panel${className ? ` ${className}` : ""}`} role="group" aria-label={label}
      onKeyDown={(e) => { if (e.key === "Escape" && !busy) { e.preventDefault(); onCancel(); } }}>
      <p className="what">{what}</p>
      <div className="start-actions">
        <button ref={btn} className={`btn btn-primary${busy ? " busy" : ""}`} disabled={busy} aria-busy={busy || undefined} onClick={onConfirm}>
          {busy ? <><span className="spinner" aria-hidden="true" />{busyLabel}</> : confirm}
        </button>
        {!busy && <button className="text-btn" onClick={onCancel}>Cancel</button>}
      </div>
      {error && <p className="start-why" role="alert">{error}</p>}
    </div>
  );
}
