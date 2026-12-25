import { describe, expect, it } from "vitest";
import type { Preview, Refused, Saved, Spec, Template } from "../lib/compose";
import { chooseOpening, isDirty, isForked, NO_PREVIEW, previewReduce, type PreviewState } from "../lib/compose-state";
import type { Draft } from "../lib/compose-draft";

import previewEx from "../../api-examples/composer/preview-collar.json";
import refusedEx from "../../api-examples/composer/preview-refused.json";
import savedEx from "../../api-examples/composer/strategy-saved.json";
import templatesEx from "../../api-examples/composer/templates.json";
import { fits } from "./examples";

// Whole answers from the shared API examples (api-examples/), with only the fields a case is about changed.
const mk = (dte: number): Spec => ({ version: 2, core: { pct: 100 }, dte, legs: [], when: {} });
const prev = (hash: string): Preview => ({ ...fits<Preview>(previewEx.body), spec_hash: hash });
const refused: Refused = { message: refusedEx.body.error.message, facts: fits<Refused["facts"]>(refusedEx.body.error.facts) };
const saved = (id: string, dte: number, hash = "h-" + id): Saved => ({ ...fits<Saved>(savedEx.body), id, name: id, spec: mk(dte), spec_hash: hash });
const tmpl: Template = { ...fits<Template[]>(templatesEx.body.templates)[0], id: "collar", spec: mk(30) };
const stored = (savedId: string | null, dte: number): Draft => ({ spec: mk(dte), from: null, savedId, savedName: null, period: "2020", custom: null });

describe("the preview of the draft", () => {
  it("an answer is current for the spec it answers, and only that one", () => {
    const a = mk(30), b = mk(45);
    const s1 = previewReduce(NO_PREVIEW, { kind: "answer", spec: a, result: { preview: prev("A") } });
    expect(s1.for).toBe(a);
    expect(s1.for === b).toBe(false); // the draft moved on: not current
  });
  it("a refusal keeps the last good preview for drawing but claims the refused spec", () => {
    const a = mk(30), b = mk(45);
    const s1 = previewReduce(NO_PREVIEW, { kind: "answer", spec: a, result: { preview: prev("A") } });
    const s2 = previewReduce(s1, { kind: "answer", spec: b, result: { refused } });
    expect(s2).toMatchObject({ for: b, refused, error: null });
    expect(s2.preview).toBe(s1.preview);
  });
  it("a failed ask claims nothing: Saved cannot read as clean and Run waits (the old preview is kept to draw)", () => {
    const a = mk(30);
    const s1 = previewReduce(NO_PREVIEW, { kind: "answer", spec: a, result: { preview: prev("A") } });
    const s2 = previewReduce(s1, { kind: "error", error: "offline" });
    expect(s2.for).toBeNull(); expect(s2.error).toBe("offline"); expect(s2.preview).toBe(s1.preview);
    const s3 = previewReduce(s2, { kind: "answer", spec: a, result: { preview: prev("A") } }); // the retry lands
    expect(s3).toMatchObject({ for: a, error: null });
  });
  it("a seed (a template's known preview) is current at once", () => {
    const a = mk(30);
    const s: PreviewState = previewReduce(NO_PREVIEW, { kind: "seed", spec: a, preview: prev("T") });
    expect(s.for).toBe(a); expect(s.preview?.spec_hash).toBe("T");
  });
});

describe("which draft opens", () => {
  const list = [saved("MINE_AAAAAAAA", 30), saved("MINE_BBBBBBBB", 45)];
  it("?id= opens the server's version of that strategy", () => {
    const o = chooseOpening({ id: "MINE_AAAAAAAA", t: null }, list, [tmpl], null);
    expect(o.spec?.dte).toBe(30); expect(o.view).toBe("compose"); expect(o.saved).toMatchObject({ id: "MINE_AAAAAAAA", hash: "h-MINE_AAAAAAAA" });
    expect(o.saved?.base).toBe(o.spec); // clean until edited
    expect(o.spec).not.toBe(list[0].spec); // a copy: editing never touches the list
  });
  it("?id= keeps an unsaved edit of that same strategy through a reload", () => {
    const o = chooseOpening({ id: "MINE_AAAAAAAA", t: null }, list, [tmpl], stored("MINE_AAAAAAAA", 45));
    expect(o.spec?.dte).toBe(45); expect(o.period).toBe("2020");
    expect(o.saved?.base).toBeNull(); // not the saved object: dirty is decided by the hash
  });
  it("?id= wins over a draft of some other strategy", () => {
    const o = chooseOpening({ id: "MINE_AAAAAAAA", t: null }, list, [tmpl], stored("MINE_BBBBBBBB", 45));
    expect(o.spec?.dte).toBe(30);
  });
  it("an unknown ?id= falls back to the kept draft, then to Start", () => {
    expect(chooseOpening({ id: "MINE_ZZZZZZZZ", t: null }, list, [tmpl], stored(null, 60)).spec?.dte).toBe(60);
    expect(chooseOpening({ id: "MINE_ZZZZZZZZ", t: null }, list, [tmpl], null)).toMatchObject({ view: "start", spec: null });
  });
  it("?t= opens a template; an unknown one is ignored", () => {
    expect(chooseOpening({ id: null, t: "collar" }, list, [tmpl], stored(null, 60)).spec?.dte).toBe(30);
    expect(chooseOpening({ id: null, t: "nope" }, list, [tmpl], stored(null, 60)).spec?.dte).toBe(60);
  });
  it("a kept draft of a strategy that has since been deleted opens as an unsaved draft", () => {
    const o = chooseOpening({ id: null, t: null }, list, [tmpl], stored("MINE_GONE0000", 60));
    expect(o.spec?.dte).toBe(60); expect(o.saved).toBeNull();
  });
  it("a kept draft of a strategy that still exists keeps its link", () => {
    expect(chooseOpening({ id: null, t: null }, list, [tmpl], stored("MINE_BBBBBBBB", 50)).saved?.id).toBe("MINE_BBBBBBBB");
  });
});

describe("Save or Saved", () => {
  const spec = mk(30), ref = { id: "MINE_AAAAAAAA", name: "a", hash: "H", sym: "SPY" as const, base: spec };
  it("is clean while the draft is the saved object, or the API's hash equals the saved one", () => {
    expect(isDirty(ref, spec, null)).toBe(false);
    expect(isDirty({ ...ref, base: null }, mk(30), "H")).toBe(false); // an edit undone
    expect(isDirty({ ...ref, base: null }, mk(45), "G")).toBe(true);
  });
  it("is dirty when the API has not answered for this draft (no hash)", () => {
    expect(isDirty({ ...ref, base: null }, mk(45), null)).toBe(true);
  });
  it("a draft that was never saved is dirty", () => { expect(isDirty(null, spec, "H")).toBe(true); });
  it("a saved strategy switched to another index is a new draft: dirty, forked, and clean again when switched back", () => {
    const q = { ...spec, underlying: "QQQ" as const };
    expect(isForked(ref, q)).toBe(true); expect(isDirty(ref, q, "H")).toBe(true); // even if the API's hash happened to equal the saved one
    expect(isForked(ref, spec)).toBe(false); expect(isForked(ref, { ...spec, underlying: "SPY" })).toBe(false); expect(isForked(null, q)).toBe(false);
    expect(isDirty({ ...ref, base: null }, { ...mk(30), underlying: "SPY" }, "H")).toBe(false);
  });
});

describe("the index it opens on", () => {
  const q = (u: "SPY" | "QQQ"): Saved => ({ ...saved("MINE_Q", 30), spec: { ...mk(30), underlying: u } });
  it("a template opens on the index in the link (absent or unknown = SPY)", () => {
    expect(chooseOpening({ id: null, t: "collar", index: "QQQ" }, [], [tmpl], null)).toMatchObject({ view: "compose", index: "QQQ", spec: { underlying: "QQQ" } });
    expect(chooseOpening({ id: null, t: "collar" }, [], [tmpl], null).spec?.underlying).toBe("SPY");
    expect(chooseOpening({ id: null, t: "collar", index: "IWM" }, [], [tmpl], null).spec?.underlying).toBe("SPY");
    expect(chooseOpening({ id: null, t: "collar", index: "qqq" }, [], [tmpl], null).spec?.underlying).toBe("QQQ"); // the link's case does not matter
  });
  it("Start opens on the link's index; a saved strategy or a kept draft opens on its own", () => {
    expect(chooseOpening({ id: null, t: null, index: "QQQ" }, [], [tmpl], null)).toMatchObject({ view: "start", index: "QQQ" });
    const o = chooseOpening({ id: "MINE_Q", t: null, index: "SPY" }, [q("QQQ")], [tmpl], null);
    expect(o.index).toBe("QQQ"); expect(o.saved).toMatchObject({ id: "MINE_Q", sym: "QQQ" });
    expect(chooseOpening({ id: null, t: null }, [], [tmpl], { ...stored(null, 30), spec: { ...mk(30), underlying: "QQQ" } }).index).toBe("QQQ");
    expect(chooseOpening({ id: null, t: null }, [q("QQQ")], [tmpl], { ...stored("MINE_Q", 30), spec: { ...mk(30), underlying: "SPY" } }).saved?.sym).toBe("QQQ"); // its draft is a fork
    // the link to a saved strategy opens it as saved, not a leftover draft of it that was switched to another index; an unsaved edit on the same index still survives a reload
    const link = chooseOpening({ id: "MINE_Q", t: null }, [q("QQQ")], [tmpl], { ...stored("MINE_Q", 45), spec: { ...mk(45), underlying: "SPY" } });
    expect(link.spec).toEqual(q("QQQ").spec); expect(link.saved?.base).toBe(link.spec);
    expect(chooseOpening({ id: "MINE_Q", t: null }, [q("QQQ")], [tmpl], { ...stored("MINE_Q", 45), spec: { ...mk(45), underlying: "QQQ" } }).spec?.dte).toBe(45);
  });
});
