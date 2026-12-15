import type { Preview, Refused, Saved, Spec, Template } from "./compose";
import type { Draft } from "./compose-draft";
import { clone, forIndex } from "./compose-draft";
import type { Sym } from "./symbols";
import { isSym, symOf } from "./symbols";

/** The composer page's decisions as pure functions, so the tests can pin them (the page itself is React state and effects). */

// ---- the preview of the draft ------------------------------------------------------------------------------------------------------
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
export const NO_PREVIEW: PreviewState = { for: null, preview: null, refused: null, error: null };

export type PreviewEvent = { kind: "answer"; spec: Spec; result: { preview: Preview } | { refused: Refused } } | { kind: "error"; error: "offline" | "signin" } | { kind: "seed"; spec: Spec; preview: Preview };

/** An answer for a spec is current for that spec only. A failed ask makes nothing current (the last good preview stays for drawing, but no
 *  answer is claimed for the draft: Saved does not read as clean, Run waits). */
export function previewReduce(s: PreviewState, e: PreviewEvent): PreviewState {
  if (e.kind === "seed") return { for: e.spec, preview: e.preview, refused: null, error: null };
  if (e.kind === "error") return { for: null, preview: s.preview, refused: null, error: e.error };
  return "preview" in e.result ? { for: e.spec, preview: e.result.preview, refused: null, error: null } : { for: e.spec, preview: s.preview, refused: e.result.refused, error: null };
}

// ---- which draft opens ----------------------------------------------------------------------------------------------------------------
export interface SavedRef { id: string; name: string; hash: string; /** the index it was saved on */ sym: Sym; /** the draft object that was saved or loaded: clean while the draft is still it */ base: Spec | null }
export interface Opening { spec: Spec | null; saved: SavedRef | null; view: "start" | "compose"; kept: boolean; period: string | null; custom: Draft["custom"]; /** the index Start opens on */ index: Sym }

/** What the page opens with. `?id=` names a saved strategy: the server's version, unless this browser holds a draft of that very strategy (an edit not saved yet
 *  survives a reload; a draft switched to another index does not, the link opens the strategy as saved). `?t=` is a template. Otherwise the draft kept in this browser (a saved id that no longer exists is dropped), otherwise Start. */
export function chooseOpening(q: { id: string | null; t: string | null; index?: string | null }, saved: Saved[], templates: Template[], stored: Draft | null): Opening {
  const byId = q.id ? saved.find((x) => x.id === q.id) : undefined;
  const ref = (x: Saved, base: Spec | null): SavedRef => ({ id: x.id, name: x.name, hash: x.spec_hash, sym: symOf(x.spec), base });
  const wanted = q.index?.toUpperCase();
  const index: Sym = isSym(wanted) ? wanted : "SPY";
  if (byId) {
    if (stored && stored.savedId === byId.id && symOf(stored.spec) === symOf(byId.spec)) return { spec: stored.spec, saved: ref(byId, null), view: "compose", kept: true, period: stored.period, custom: stored.custom, index: symOf(stored.spec) };
    const draft = clone(byId.spec);
    return { spec: draft, saved: ref(byId, draft), view: "compose", kept: true, period: null, custom: null, index: symOf(draft) };
  }
  const tmpl = q.t ? templates.find((x) => x.id === q.t) : undefined;
  if (tmpl) return { spec: forIndex(tmpl.spec, index), saved: null, view: "compose", kept: true, period: null, custom: null, index };
  if (stored) {
    const was = stored.savedId ? saved.find((x) => x.id === stored.savedId) : undefined;
    return { spec: stored.spec, saved: was ? ref(was, null) : null, view: "compose", kept: true, period: stored.period, custom: stored.custom, index: symOf(stored.spec) };
  }
  return { spec: null, saved: null, view: "start", kept: false, period: null, custom: null, index };
}

/** Does Save have something to save? Not while the draft is the object that was saved or loaded, nor when the API says the draft has the very hash that was saved. */
export function isDirty(saved: SavedRef | null, spec: Spec | null, apiHash: string | null): boolean {
  if (!saved || !spec) return true;
  if (isForked(saved, spec)) return true;
  return !(spec === saved.base || (apiHash != null && apiHash === saved.hash));
}

/** A saved strategy whose index has been switched is a new draft derived from it (the index is what it is: overwriting the SPY strategy with a QQQ one would lose it).
 *  The page then says `Save as new`, hides Delete and calls it a draft; switching back makes it the saved one again. */
export const isForked = (saved: SavedRef | null, spec: Spec | null): boolean => !!saved && !!spec && symOf(spec) !== saved.sym;
