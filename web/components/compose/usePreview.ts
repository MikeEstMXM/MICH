"use client";
import { useEffect, useState } from "react";
import type { Preview, Refused, Spec } from "@/lib/compose";
import { ComposeError, previewSpec } from "@/lib/compose";

export interface PreviewState {
  /** the spec object this answer is for: a draft that has changed since is a different object, so `for === spec` says the answer is current */
  for: Spec | null;
  /** the last spec the API accepted (kept while the draft is refused or the next answer is on its way) */
  preview: Preview | null;
  /** why the API refused `for`, as facts */
  refused: Refused | null;
  /** the preview could not be had: offline, or the Access session lapsed */
  error: "offline" | "signin" | null;
}

const DEBOUNCE_MS = 150;

/** The preview of the draft: the API's sentence, curve, legs, minimum and facts, asked ~150 ms after the last change (the first one at once).
 *  A slower, older answer never overwrites a newer one. */
export function usePreview(spec: Spec | null): PreviewState {
  const [state, setState] = useState<PreviewState>({ for: null, preview: null, refused: null, error: null });
  useEffect(() => {
    if (!spec) return;
    const ctl = new AbortController();
    const timer = setTimeout(() => {
      previewSpec(spec, ctl.signal).then((r) => {
        if (ctl.signal.aborted) return;
        setState((s) => ("preview" in r ? { for: spec, preview: r.preview, refused: null, error: null } : { for: spec, preview: s.preview, refused: r.refused, error: null }));
      }).catch((e) => {
        if (ctl.signal.aborted || (e as Error).name === "AbortError") return;
        setState((s) => ({ ...s, for: spec, error: e instanceof ComposeError && e.kind === "signin" ? "signin" : "offline" }));
      });
    }, state.for ? DEBOUNCE_MS : 0);
    return () => { clearTimeout(timer); ctl.abort(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `state.for` only decides the first delay
  }, [spec]);
  return state;
}
