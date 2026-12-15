"use client";
import { useEffect, useRef, useState } from "react";
import type { Spec } from "@/lib/compose";
import { runToResult } from "@/lib/compose";
import type { OverlayGroup } from "@/lib/overlay";
import { alignOverlay, benchmarkAsResult, bhSym, findItem, sameRange } from "@/lib/overlay";
import type { OptionsMeta, OptionsResult } from "@/lib/options";
import { getOptionsResult, hasResult } from "@/lib/options";
import type { Sym } from "@/lib/symbols";
import type { Overlay } from "@/lib/types";
import type { Finished } from "./useRunner";

/** Another strategy (or another index's buy and hold) as a third line on the result. A standard period uses the stored result of the strategy when it covers exactly the run's
 *  dates (a QQQ run of `2010-2023` starts in 2012, so SPY's stored 2010-2023 does not: it is run over the dates instead); other dates run it (the worker caches), which only a
 *  strategy with a spec can do: a saved one, or a built-in that has a template. `failed` counts the times it could not be had. */
export function useOverlay(key: string, base: Finished | null, meta: OptionsMeta | null, groups: OverlayGroup[], builtinSpecs: Record<string, Spec>, blank: Spec | null, sym: Sym) {
  const [overlay, setOverlay] = useState<Overlay | null>(null);
  const [failed, setFailed] = useState(0); // a counter: every failure is a new event for the page to react to
  const [loading, setLoading] = useState(false);
  const cache = useRef(new Map<string, OptionsResult>());
  const data = base?.data;
  // the list is refreshed after a Save or a Delete: that must not restart an overlay in flight, so the effect keys on what it reads of the list, not on the list
  const metaRef = useRef(meta), groupsRef = useRef(groups);
  metaRef.current = meta; groupsRef.current = groups;
  const listed = meta?.strategies.find((s) => s.key === key);
  const sig = listed ? `${listed.spec_hash ?? ""}|${listed.mine ? 1 : 0}|${listed.underlying ?? ""}` : "";

  useEffect(() => {
    setOverlay(null);
    const meta = metaRef.current, item = findItem(groupsRef.current, key);
    if (!key || !base || !data || !meta || !item) return;
    const strategy = meta.strategies.find((s) => s.key === key);
    const bh = bhSym(key);
    if (!strategy && !bh) return;
    setLoading(true);
    const ctl = new AbortController();
    const id = `${key}|${strategy?.spec_hash ?? ""}|${base.from}|${base.to}`;
    (async () => {
      let other = cache.current.get(id);
      if (!other) {
        let stored: OptionsResult | null = null;
        // a stored result the list still shows can be gone or be being run again (404 not_ready): that is not a failure, the strategy is simply run over the dates
        if (strategy && base.periodId && hasResult(meta, key, base.periodId) && (!strategy.runs || strategy.runs[base.periodId] === "done")) {
          try { stored = await getOptionsResult({ s: key, p: base.periodId }, ctl.signal); } catch (e) { if ((e as Error).name === "AbortError") throw e; }
        }
        if (stored && sameRange(stored, data)) other = stored;
        else if (strategy?.mine) other = await runToResult({ strategy: key }, base.from, base.to, ctl.signal);
        else {
          const spec = bh ? (blank ? { ...blank, underlying: bh, core: { pct: 100 } } : null) : builtinSpecs[key];
          if (!spec) throw new Error("no way to run it");
          const r = await runToResult({ spec }, base.from, base.to, ctl.signal);
          other = bh ? benchmarkAsResult(r) : r;
        }
        cache.current.set(id, other);
      }
      const o = alignOverlay(data, other, item.label, item.sym !== sym);
      if (!o) throw new Error("different sessions");
      if (!ctl.signal.aborted) { setOverlay(o); setLoading(false); }
    })().catch((e) => { if (!ctl.signal.aborted && (e as Error).name !== "AbortError") { setFailed((n) => n + 1); setLoading(false); } });
    return () => { ctl.abort(); setLoading(false); };
    // `base` is covered by `data` and the dates it was run over
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, data, sig, builtinSpecs, blank, sym]);
  return { overlay, failed, loading };
}
