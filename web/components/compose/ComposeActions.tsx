"use client";
import { useEffect, useRef } from "react";
import { joinMeta } from "@/lib/meta";

export type RunView = { status: "idle" } | { status: "queued"; ahead: number | null } | { status: "running"; elapsed: number } | { status: "failed"; error: string };

const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

/** Run and Save, and what stands in their way. A fact that blocks the run holds the button and says why underneath; a failed run says why in the same place. */
export function ComposeActions({ runLabel, run, why, canRun, dirty, forked, savePanel, name, setName, saving, saveError, onRun, onOpenSave, onSave, onCancelSave }: {
  runLabel: string; run: RunView; why: string[] | null; canRun: boolean; dirty: boolean; /** a saved strategy on another index: Save makes a new one */ forked: boolean; savePanel: boolean; name: string; setName: (n: string) => void;
  saving: boolean; saveError: string; onRun: () => void; onOpenSave: () => void; onSave: () => void; onCancelSave: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (savePanel) { input.current?.focus(); input.current?.select(); } else if (wasOpen.current) opener.current?.focus();
    wasOpen.current = savePanel;
  }, [savePanel]);

  if (savePanel) {
    return (
      <div className="start-panel" role="group" aria-label="Save" onKeyDown={(e) => { if (e.key === "Escape" && !saving) { e.preventDefault(); onCancelSave(); } }}>
        <div className="field"><label className="label" htmlFor="cmp-name">Name</label>
          <div className={`input${saving ? " disabled" : ""}`}>
            <input id="cmp-name" ref={input} value={name} maxLength={40} autoComplete="off" enterKeyHint="done" disabled={saving}
              onChange={(e) => setName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); onSave(); } }} />
          </div></div>
        <div className="start-actions">
          <button type="button" className={`btn btn-primary${saving ? " busy" : ""}`} disabled={saving || !name.trim()} aria-busy={saving || undefined} onClick={onSave}>
            {saving ? <><span className="spinner" aria-hidden="true" />Saving&hellip;</> : "Save"}
          </button>
          {!saving && <button type="button" className="text-btn" onClick={onCancelSave}>Cancel</button>}
        </div>
        {saveError && <p className="start-why" role="alert">{saveError}</p>}
      </div>
    );
  }
  const busy = run.status === "queued" || run.status === "running";
  const line = why ?? (run.status === "failed" ? ["Run failed", run.error] : null);
  return (
    <>
      <div className="row">
        <button type="button" className={`btn btn-primary${busy ? " busy" : ""}`} disabled={!canRun || busy} aria-busy={busy || undefined} onClick={onRun}>
          {run.status === "queued" ? <><span className="spinner" aria-hidden="true" />{joinMeta(["Waiting", run.ahead ? `${run.ahead} ahead` : ""])}</>
            : run.status === "running" ? <><span className="spinner" aria-hidden="true" />Running <span className="el">{clock(run.elapsed)}</span></>
            : runLabel}
        </button>
        <button type="button" ref={opener} className="btn btn-secondary" disabled={!dirty} onClick={onOpenSave}>{forked ? "Save as new" : dirty ? "Save" : "Saved"}</button>
      </div>
      {line && <p className="start-why">{joinMeta(line)}</p>}
    </>
  );
}
