"use client";
import { useEffect, useRef, useState } from "react";
import type { Spec } from "@/lib/compose";
import { runToResult } from "@/lib/compose";
import { alignOverlay } from "@/lib/overlay";
import type { OptionsMeta, OptionsResult } from "@/lib/options";
import { getOptionsResult, hasResult } from "@/lib/options";
import type { Overlay } from "@/lib/types";
import type { Finished } from "./useRunner";

/** Another strategy as a third line on the result. A standard period uses the stored result of the strategy; other dates run it (the worker caches),
 *  which only a strategy with a spec can do: a saved one, or a built-in that has a template. `failed` is set when it cannot be had. */
export function useOverlay(key: string, base: Finished | null, meta: OptionsMeta | null, builtinSpecs: Record<string, Spec>) {
  const [overlay, setOverlay] = useState<Overlay | null>(null);
  const [failed, setFailed] = useState(0); // a counter: every failure is a new event for the page to react to
  const [loading, setLoading] = useState(false);
  const cache = useRef(new Map<string, OptionsResult>());
  const data = base?.data;
  // the list is refreshed after a Save or a Delete: that must not restart an overlay in flight, so the effect keys on what it reads of the list, not on the list
  const metaRef = useRef(meta);
  metaRef.current = meta;
  const listed = meta?.strategies.find((s) => s.key === key);
  const sig = listed ? `${listed.spec_hash ?? ""}|${listed.mine ? 1 : 0}` : "";

  useEffect(() => {
    setOverlay(null);
    const meta = metaRef.current;
    if (!key || !base || !data || !meta) return;
    const strategy = meta.strategies.find((s) => s.key === key);
    if (!strategy) return;
    setLoading(true);
    const ctl = new AbortController();
    const id = `${key}|${strategy.spec_hash ?? ""}|${base.from}|${base.to}`;
    (async () => {
      let other = cache.current.get(id);
      if (!other) {
        if (base.periodId && hasResult(meta, key, base.periodId)) other = await getOptionsResult({ s: key, p: base.periodId }, ctl.signal);
        else if (strategy.mine) other = await runToResult({ strategy: key }, base.from, base.to, ctl.signal);
        else if (builtinSpecs[key]) other = await runToResult({ spec: builtinSpecs[key] }, base.from, base.to, ctl.signal);
        else throw new Error("no way to run it");
        cache.current.set(id, other);
      }
      const o = alignOverlay(data, other, strategy.label);
      if (!o) throw new Error("different sessions");
      if (!ctl.signal.aborted) { setOverlay(o); setLoading(false); }
    })().catch((e) => { if (!ctl.signal.aborted && (e as Error).name !== "AbortError") { setFailed((n) => n + 1); setLoading(false); } });
    return () => { ctl.abort(); setLoading(false); };
    // `base` is covered by `data` and the dates it was run over
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, data, sig, builtinSpecs]);
  return { overlay, failed, loading };
}
