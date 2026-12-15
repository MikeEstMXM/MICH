"use client";
import { Fragment, useEffect, useRef, useState } from "react";
import { wordDiff, type Piece } from "@/lib/compose-draft";
import { num } from "@/lib/format";
import { codeLine, joinMeta } from "@/lib/meta";

/** The sentence. When it changes, the words that changed are underlined in the accent for a moment (the one authored motion besides the shape). */
function Sentence({ text, className }: { text: string; className?: string }) {
  const prev = useRef<string | null>(null);
  const [parts, setParts] = useState<Piece[]>([{ text, changed: false }]);
  useEffect(() => {
    setParts(wordDiff(prev.current, text));
    prev.current = text;
  }, [text]);
  return (
    <p className={`cmp-sentence${className ? ` ${className}` : ""}`}>
      {parts.map((x, i) => (x.changed ? <mark key={`${text}|${i}`}>{x.text}</mark> : <Fragment key={i}>{x.text}</Fragment>))}
    </p>
  );
}

/** The minimum capital line: `Min $70,800 \u00b7 at SPY $707.10` (the index named). */
function Min({ amount, spot, sym, className }: { amount: number | null | undefined; spot: number | null | undefined; sym: string; className?: string }) {
  return <p className={`cmp-min${className ? ` ${className}` : ""}`}>{joinMeta([`Min ${amount == null ? "\u2014" : "$" + num(amount)}`, spot ? `at ${sym} $${spot.toFixed(2)}` : ""])}</p>;
}

/** Title, sentence and minimum. On Start there is no code line, and on desktop the sentence and minimum follow the template under the pointer. */
export function ComposeHead({ title, code, draft, sentence, amount, spot, sym, start, stale = false }: {
  title: string; sym: string; code: string; draft: boolean; sentence: string | null; amount: number | null | undefined; spot: number | null | undefined; start: boolean;
  /** the draft is one the API refuses: the sentence and minimum are the last good ones, shown at half strength */
  stale?: boolean;
}) {
  const quiet = [start ? "desk-only" : "", stale ? "stale" : ""].filter(Boolean).join(" ");
  return (
    <header className="cmp-head cmp-col">
      <div className="strat-title">
        <span className="nm">{title}</span>
        {!start && <span className="code">{draft ? joinMeta([<span key="d" className="draft">draft</span>, codeLine(code)]) : codeLine(code)}</span>}
      </div>
      {sentence != null && <Sentence text={sentence} className={quiet} />}
      {sentence != null && <Min amount={amount} spot={spot} sym={sym} className={quiet} />}
    </header>
  );
}
