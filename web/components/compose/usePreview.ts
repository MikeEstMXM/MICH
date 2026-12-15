"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { Preview, Spec } from "@/lib/compose";
import { ComposeError, previewSpec } from "@/lib/compose";
import { NO_PREVIEW, previewReduce, type PreviewState } from "@/lib/compose-state";

const DEBOUNCE_MS = 150;
const RETRY_MS = 3000;

/** The preview of the draft: the API's sentence, curve, legs, minimum and facts, asked ~150 ms after the last change (the first one at once).
 *  A slower, older answer never overwrites a newer one; an ask that fails is asked again every few seconds until it answers. `seed` hands it an
 *  answer already in hand (a template's) so the page does not show the previous strategy's words under the new title while the ask is out. */
export function usePreview(spec: Spec | null): PreviewState & { seed: (spec: Spec, preview: Preview) => void } {
  const [state, setState] = useState<PreviewState>(NO_PREVIEW);
  const [again, setAgain] = useState(0);
  const asked = useRef(false);
  useEffect(() => {
    if (!spec) return;
    const ctl = new AbortController();
    let retry: ReturnType<typeof setTimeout> | undefined;
    const timer = setTimeout(() => {
      previewSpec(spec, ctl.signal).then((result) => {
        if (!ctl.signal.aborted) setState((s) => previewReduce(s, { kind: "answer", spec, result }));
      }).catch((e) => {
        if (ctl.signal.aborted || (e as Error).name === "AbortError") return;
        const error = e instanceof ComposeError && e.kind === "signin" ? "signin" : "offline";
        setState((s) => previewReduce(s, { kind: "error", error }));
        if (error === "offline") retry = setTimeout(() => setAgain((n) => n + 1), RETRY_MS);
      });
    }, asked.current ? DEBOUNCE_MS : 0);
    asked.current = true;
    return () => { clearTimeout(timer); clearTimeout(retry); ctl.abort(); };
  }, [spec, again]);
  const seed = useCallback((s: Spec, p: Preview) => setState((prev) => previewReduce(prev, { kind: "seed", spec: s, preview: p })), []);
  return { ...state, seed };
}
