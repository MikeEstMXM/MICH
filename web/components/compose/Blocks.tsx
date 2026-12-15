"use client";
import { type ReactNode } from "react";
import type { Exit, Fact, Leg, PreviewLeg, Spec } from "@/lib/compose";
import { symOf } from "@/lib/symbols";
import type { Cond, CondKind, ExitMode } from "@/lib/compose-draft";
import {
  addCondition, addLeg, BUDGET, conditions, conditionText, DELTA, DTES, exitOf, exitRange, factsOfLeg, factsOfSpec, IV, isPct, isPer100, legSub, legTitle, MAX_LEGS, PER100,
  removeCondition, removeLeg, setCondKind, setCondSide, setCondValue, setCore, setCoreExact, setDelta, setDte, setExitMode, setExitValue, setQtyMode, setQtyValue, setSide,
  setStrikeMode, setStrikePct, setType, SMA_CHOICES, strikeText, strikeValue, tidy,
} from "@/lib/compose-draft";
import { num } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { Icon } from "../Icon";
import { CoreLine, pos, StrikeLine } from "./PriceLine";
import { Seg } from "./Seg";
import { Stepper } from "./Stepper";

/** What is open: the holding, a leg, or a condition. One at a time. */
export type Open = null | "core" | `leg:${number}` | `cond:${CondKind}`;

const factLine = (f: Fact) => <span key={f.text} className={`fact-line${f.blocking ? " off" : ""}`}>{joinMeta(tidy(f.text).split(" \u00b7 "))}</span>;

/** The foot of every editor: Remove (left) and Done (right). */
function EditFoot({ onRemove, onDone }: { onRemove?: () => void; onDone: () => void }) {
  return (
    <div className="cmp-edit-foot">
      {onRemove ? <button type="button" className="text-btn remove" onClick={onRemove}>Remove</button> : <span />}
      <button type="button" className="text-btn" onClick={onDone}>Done</button>
    </div>
  );
}

/** One tappable row: its editor opens inline under it. */
function Row({ id, open, onToggle, className = "", children }: { id: string; open: boolean; onToggle: () => void; className?: string; children: ReactNode }) {
  return <button type="button" id={`row-${id}`} className={`cmp-row${className ? ` ${className}` : ""}`} aria-expanded={open} aria-controls={`ed-${id}`} onClick={onToggle}>{children}</button>;
}

// ---- Holding ---------------------------------------------------------------------------------------------------------------------------
export function HoldingBlock({ spec, open, setOpen, edit }: { spec: Spec; open: Open; setOpen: (o: Open) => void; edit: (f: (s: Spec) => Spec) => void }) {
  const c = spec.core.pct, isOpen = open === "core", sym = symOf(spec);
  return (
    <section className="cmp-sec" aria-label="Holding">
      <div className="sec-head"><h2>Holding</h2></div>
      <ul className="cmp-list"><li>
        <Row id="core" open={isOpen} onToggle={() => setOpen(isOpen ? null : "core")}>
          <span className="who"><span className="nm">{sym}</span>{c < 100 && <span className="sub">{c === 0 ? "all cash" : `${100 - c}% cash`} at the T-bill rate</span>}</span>
          <span className="ptrack fill" aria-hidden="true"><span className="bar" style={{ width: `${c}%` }} /></span><span className="val">{c}%</span>
        </Row>
        {isOpen && (
          <div className="cmp-edit" id="ed-core">
            <CoreLine pct={c} sym={sym} onPct={(p) => edit((s) => setCore(s, p))} />
            <Stepper value={c} unit={`% ${sym}`} min={0} max={100} step={1} label={sym} onChange={(v) => edit((s) => setCoreExact(s, v))} />
            <EditFoot onDone={() => setOpen(null)} />
          </div>
        )}
      </li></ul>
    </section>
  );
}

// ---- Legs ----------------------------------------------------------------------------------------------------------------------------
const exitCtl = (l: Leg, dte: number, i: number, edit: (f: (s: Spec) => Spec) => void) => {
  const x = exitOf(l);
  if (x.type === "expiry") return null;
  if (x.type === "close_at_dte") return <Stepper value={x.dte} unit="days left" min={1} max={dte - 1} label="Close at" onChange={(v) => edit((s) => setExitValue(s, i, v))} />;
  const r = exitRange(l.side, x.type);
  return <Stepper value={x.pct} unit={x.type === "take_profit_pct" ? "% profit" : "% loss"} min={r.min} max={r.max} step={r.step} label={x.type === "take_profit_pct" ? "Take profit at" : "Stop at"} onChange={(v) => edit((s) => setExitValue(s, i, v))} />;
};
const exitMode = (x: Exit): ExitMode => x.type;

function LegEditor({ spec, i, today, spot, setOpen, edit }: { spec: Spec; i: number; today: PreviewLeg | undefined; spot: number | null; setOpen: (o: Open) => void; edit: (f: (s: Spec) => Spec) => void }) {
  const l = spec.legs[i];
  const pct = isPct(l);
  const here = pct ? l.strike.pct_of_spot : today?.strike_pct ?? 100; // where the handle sits: the strike, or where this delta sits today
  const ghosts = spec.legs.map((o, j) => (j === i ? null : isPct(o) ? o.strike.pct_of_spot : null)).filter((g): g is number => g != null);
  const label = pct ? `${here}%${spot ? ` \u00b7 $${num(spot * here / 100)}` : ""}` : `\u0394${strikeValue(l).toFixed(2)} \u00b7 ${Math.round(here)}% today`;
  return (
    <div className="cmp-edit" id={`ed-leg:${i}`}>
      <div className="pair">
        <Seg label="Side" className="sans" options={[["buy", "Buy"], ["sell", "Sell"]]} value={l.side} onPick={(v) => edit((s) => setSide(s, i, v))} />
        <Seg label="Type" className="sans" options={[["put", "Put"], ["call", "Call"]]} value={l.type} onPick={(v) => edit((s) => setType(s, i, v))} />
      </div>
      <div className="field">
        <div className="label-row"><span className="label">Strike</span>
          <Seg label="Strike by" className="small" options={[["pct", "%"], ["delta", "\u0394"]]} value={pct ? "pct" : "delta"} onPick={(m) => edit((s) => setStrikeMode(s, i, m, today))} /></div>
        <StrikeLine pct={here} label={label} sell={l.side === "sell"} ghosts={ghosts} spot={spot} sym={symOf(spec)} draggable={pct} valueText={label} onPct={(p) => edit((s) => setStrikePct(s, i, p))} />
        {!pct && <Stepper value={strikeValue(l)} unit="delta" min={DELTA.min} max={DELTA.max} step={DELTA.step} label="Delta" onChange={(v) => edit((s) => setDelta(s, i, v))} />}
      </div>
      <div className="field">
        <div className="label-row"><span className="label">Size</span>
          {l.side === "buy" && <Seg label="Size by" className="small" options={[["per100", "Per 100"], ["budget", "Budget"]]} value={isPer100(l) ? "per100" : "budget"} onPick={(m) => edit((s) => setQtyMode(s, i, m))} />}</div>
        {isPer100(l)
          ? <Stepper value={l.qty.per_100_shares} unit="per 100 shares" min={PER100.min} max={PER100.max} step={PER100.step} label="Size" onChange={(v) => edit((s) => setQtyValue(s, i, v))} />
          : <Stepper value={(l.qty as { risk_budget_pct: number }).risk_budget_pct} unit="% a year" min={BUDGET.min} max={BUDGET.max} step={BUDGET.step} label="Budget" onChange={(v) => edit((s) => setQtyValue(s, i, v))} />}
      </div>
      <div className="field"><span className="label">Exit</span>
        <Seg label="Exit" className="sans" options={[["expiry", "Expiry"], ["close_at_dte", "Days left"], ["take_profit_pct", "Profit"], ["stop_loss_pct", "Loss"]]} value={exitMode(exitOf(l))} onPick={(m) => edit((s) => setExitMode(s, i, m))} />
        {exitCtl(l, spec.dte, i, edit)}
      </div>
      <EditFoot onRemove={() => { edit((s) => removeLeg(s, i)); setOpen(null); }} onDone={() => setOpen(null)} />
    </div>
  );
}

export function LegsBlock({ spec, facts, legs, spot, open, setOpen, edit }: {
  spec: Spec; facts: Fact[]; legs: PreviewLeg[]; spot: number | null; open: Open; setOpen: (o: Open) => void; edit: (f: (s: Spec) => Spec) => void;
}) {
  const dot = (l: Leg, i: number) => (isPct(l) ? l.strike.pct_of_spot : legs[i]?.strike_pct ?? 100) / 100;
  return (
    <section className="cmp-sec" aria-label="Legs" id="legs">
      <div className="sec-head"><h2>Legs</h2><span className="count">{spec.legs.length} of {MAX_LEGS}</span></div>
      <ul className="cmp-list">
        {spec.legs.map((l, i) => {
          const isOpen = open === `leg:${i}`;
          return (
            <li key={i}>
              <Row id={`leg:${i}`} open={isOpen} onToggle={() => setOpen(isOpen ? null : `leg:${i}`)}>
                <span className="who"><span className="nm">{legTitle(l)}</span><span className="sub">{legSub(l)}</span></span>
                <span className="ptrack" aria-hidden="true">
                  <span className="spot" />
                  {spec.legs.map((o, j) => (j === i ? null : <span key={j} className="ghost" style={{ left: `${pos(dot(o, j))}%` }} />))}
                  <span className={`dot${l.side === "sell" ? " sell" : ""}`} style={{ left: `${pos(dot(l, i))}%` }} />
                </span>
                <span className="val">{strikeText(l)}</span>
                {factsOfLeg(facts, i).map(factLine)}
              </Row>
              {isOpen && <LegEditor spec={spec} i={i} today={legs[i]} spot={spot} setOpen={setOpen} edit={edit} />}
            </li>
          );
        })}
        {spec.legs.length < MAX_LEGS && (
          <li><button type="button" className="cmp-row add" onClick={() => { edit(addLeg); setOpen(`leg:${spec.legs.length}`); }}><span className="nm">Add a leg</span><Icon name="plus" /></button></li>
        )}
      </ul>
      {factsOfSpec(facts).filter((f) => !/^No legs/.test(f.text)).map((f) => <p key={f.text} className="start-why">{joinMeta(tidy(f.text).split(" \u00b7 "))}</p>)}
      {spec.legs.length > 0 && (
        <div className="field" style={{ marginTop: "var(--space-4)" }}><span className="label">Days to expiry</span>
          <Seg label="Days to expiry" options={DTES.map((d) => [d, d] as [number, number])} value={spec.dte} onPick={(d) => edit((s) => setDte(s, d))} /></div>
      )}
    </section>
  );
}

// ---- Only when -------------------------------------------------------------------------------------------------------------------------
function CondEditor({ c, spec, setOpen, edit }: { c: Cond; spec: Spec; setOpen: (o: Open) => void; edit: (f: (s: Spec) => Spec) => void }) {
  const other: CondKind = c.kind === "sma" ? "iv" : "sma";
  const otherTaken = conditions(spec.when).some((x) => x.kind === other);
  return (
    <div className="cmp-edit" id={`ed-cond:${c.kind}`}>
      <Seg label="Condition" className="sans" options={[["sma", `${symOf(spec)} trend`], ["iv", "Volatility"]]} value={c.kind} disabled={otherTaken ? [other] : []}
        onPick={(k) => { edit((s) => setCondKind(s, c.kind, k)); setOpen(`cond:${k}`); }} />
      <Seg label="Direction" className="sans" options={[["above", "Above"], ["below", "Below"]]} value={c.side} onPick={(v) => edit((s) => setCondSide(s, c.kind, v))} />
      {c.kind === "sma"
        ? <div className="field"><span className="label">Average</span><Seg label="Days" options={SMA_CHOICES.map((d) => [d, `${d}d`] as [number, string])} value={c.value} onPick={(d) => edit((s) => setCondValue(s, "sma", d))} /></div>
        : <div className="field"><span className="label">Implied volatility</span><Stepper value={c.value} unit="%" min={IV.min} max={IV.max} label="Implied volatility" onChange={(v) => edit((s) => setCondValue(s, "iv", v))} /></div>}
      <EditFoot onRemove={() => { edit((s) => removeCondition(s, c.kind)); setOpen(null); }} onDone={() => setOpen(null)} />
    </div>
  );
}

export function ConditionsBlock({ spec, facts, open, setOpen, edit }: { spec: Spec; facts: Fact[]; open: Open; setOpen: (o: Open) => void; edit: (f: (s: Spec) => Spec) => void }) {
  const list = conditions(spec.when);
  const noLegs = factsOfSpec(facts).find((f) => /^No legs/.test(f.text));
  return (
    <section className="cmp-sec" aria-label="Only when">
      <div className="sec-head"><h2>Only when</h2></div>
      <ul className="cmp-list">
        {list.map((c) => {
          const isOpen = open === `cond:${c.kind}`;
          return (
            <li key={c.kind}>
              <Row id={`cond:${c.kind}`} className="wide" open={isOpen} onToggle={() => setOpen(isOpen ? null : `cond:${c.kind}`)}>
                <span className="who"><span className="nm">{conditionText(c, symOf(spec))}</span></span><span />
                {noLegs && <span className="fact-line">{tidy(noLegs.text)}</span>}
              </Row>
              {isOpen && <CondEditor c={c} spec={spec} setOpen={setOpen} edit={edit} />}
            </li>
          );
        })}
        {list.length === 0 && (
          <li><button type="button" className="cmp-row wide quiet" onClick={() => { edit(addCondition); setOpen("cond:sma"); }}><span className="nm">Always</span><Icon name="plus" /></button></li>
        )}
        {list.length === 1 && (
          <li><button type="button" className="cmp-row add" onClick={() => { edit(addCondition); setOpen(list[0].kind === "sma" ? "cond:iv" : "cond:sma"); }}><span className="nm">Add a condition</span><Icon name="plus" /></button></li>
        )}
      </ul>
    </section>
  );
}
