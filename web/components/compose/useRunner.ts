"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { Spec } from "@/lib/compose";
import { ComposeError, pollRun, startRun } from "@/lib/compose";
import type { OptionsResult } from "@/lib/options";

export type RunState = { status: "idle" } | { status: "queued"; ahead: number | null } | { status: "running"; since: number } | { status: "failed"; error: string };
export interface Finished { data: OptionsResult; spec: Spec; from: string; to: string; periodId: string | null }

/** The Run button's job: start the backtest, follow it (queue position, then running), hand over the result or say why it failed.
 *  One at a time: starting another drops the first. Leaving the page stops asking. */
export function useRunner(onDone: (r: Finished) => void, onSignedOut: () => void) {
  const [run, setRun] = useState<RunState>({ status: "idle" });
  const ctl = useRef<AbortController | null>(null);
  const done = useRef(onDone), out = useRef(onSignedOut);
  done.current = onDone; out.current = onSignedOut;
  useEffect(() => () => ctl.current?.abort(), []);

  const start = useCallback(async (spec: Spec, from: string, to: string, periodId: string | null) => {
    ctl.current?.abort();
    const c = new AbortController();
    ctl.current = c;
    setRun({ status: "queued", ahead: null });
    try {
      const first = await startRun({ spec }, from, to);
      const job = await pollRun(first, c.signal, (j) => {
        if (c.signal.aborted) return;
        setRun((prev) => (j.status === "running" ? { status: "running", since: prev.status === "running" ? prev.since : Date.now() } : j.status === "queued" ? { status: "queued", ahead: j.ahead } : prev));
      });
      if (c.signal.aborted) return;
      if (job.status === "done" && job.result) { done.current({ data: job.result, spec, from, to, periodId }); setRun({ status: "idle" }); }
      else setRun({ status: "failed", error: job.error ?? "the run failed" });
    } catch (e) {
      if (c.signal.aborted || (e as Error).name === "AbortError") return;
      if (e instanceof ComposeError && e.kind === "signin") { out.current(); return; }
      // the API's own words when it answered (a worker that is down, a full queue), "can't reach MICH" when nothing answered
      const said = e instanceof ComposeError && (e.kind === "refused" || e.status > 0) ? e.message.replace(/\.$/, "").replace(/^./, (m) => m.toLowerCase()) : null;
      setRun({ status: "failed", error: said ?? (e instanceof ComposeError ? "can't reach MICH" : "the run failed") });
    }
  }, []);
  const reset = useCallback(() => setRun((prev) => (prev.status === "failed" ? { status: "idle" } : prev)), []); // a failure is about the draft it ran: edit the draft and it goes
  return { run, start, reset };
}
