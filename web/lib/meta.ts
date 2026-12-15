import { createElement, Fragment, type ReactNode } from "react";

// Spaces on both sides, as in the design system's markup: the dot has no text size of its own, so its margin comes to nothing.
const SEP = createElement(Fragment, null, " ", createElement("span", { className: "sep-dot" }, "\u00b7"), " ");

/** Joins the parts of a meta line with the design system's separator dot. Empty parts are skipped.
 *  The "·" stays inside the span, so copied text and screen readers still get a plain separator. */
export function joinMeta(parts: ReactNode[]): ReactNode {
  const kept = parts.filter((p) => p != null && p !== false && p !== "");
  return createElement(
    Fragment, null,
    ...kept.map((p, i) => createElement(Fragment, { key: i }, i > 0 && SEP, p)),
  );
}

/** A composer code line (`+P95 \u2212C110 \u00b7 30d`, from the API) with its separators as the design system's dots. */
export const codeLine = (text: string): ReactNode => joinMeta(text.split(" \u00b7 "));
