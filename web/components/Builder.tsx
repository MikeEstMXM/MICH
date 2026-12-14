"use client";
import { useState } from "react";
import type { Form, Holding, Meta, Period } from "@/lib/types";
import { PERIODS } from "@/lib/types";
import { fd, num } from "@/lib/format";
import { equalise, totalWeight, weightsOff } from "@/lib/weights";
import { joinMeta } from "@/lib/meta";
import { Icon } from "./Icon";

const QUICK: Record<string, { label: string; ids: [string, number][] }> = {
  big: { label: "Big Tech five", ids: [["AAPL", 20], ["MSFT", 20], ["NVDA", 20], ["AMZN", 20], ["GOOGL", 20]] },
  qqq: { label: "Just QQQ", ids: [["QQQ", 100]] },
  svb: { label: "With a failure: SIVB", ids: [["AAPL", 25], ["MSFT", 25], ["NVDA", 25], ["SIVB", 25]] },
};

function HoldingRow({ h, i, form, rev, onWeight, onRemove }: { h: Holding; i: number; form: Form; rev: number; onWeight: (i: number, v: number) => void; onRemove: (i: number) => void }) {
  let note: React.ReactNode = null;
  if (h.problem) note = <div className="note err"><Icon name="warning-triangle" size={16} /><span>{h.problem}</span></div>;
  else if (h.last_trade && h.last_trade < form.from) {
    note = <div className="note err"><Icon name="warning-triangle" size={16} /><span>Stopped trading {fd(h.last_trade)}, before your start date, so it can&apos;t be bought. Remove it or move the start date earlier.</span></div>;
  } else if (h.first_trade && h.first_trade > form.to) {
    note = <div className="note err"><Icon name="warning-triangle" size={16} /><span>Only starts trading {fd(h.first_trade)}, after your end date. Remove it or move the end date later.</span></div>;
  } else if (h.first_trade && h.first_trade > form.from) {
    note = <div className="note"><Icon name="info-circle" size={16} /><span>First trades {fd(h.first_trade)}, after your start. Its share is held as cash until then.</span></div>;
  } else if (h.delisted && h.successor_symbol) {
    note = <div className="note"><Icon name="info-circle" size={16} /><span>Renamed {h.successor_symbol}. This is the history under the old ticker only.</span></div>;
  }
  const blocked = !!(h.problem || (h.last_trade && h.last_trade < form.from) || (h.first_trade && h.first_trade > form.to));
  return (
    <div className={`holding${blocked ? " error" : ""}`}>
      <div className="who">
        <div className="sym">{h.symbol}{h.problem && <span className="tag tag-error">Unknown</span>}</div>
        <div className="name">{h.name ?? (h.problem ? "Not in the dataset" : "")}</div>
        {h.delisted && h.last_trade && !h.problem && <div><span className="tag tag-delisted">Delisted {fd(h.delist_date ?? h.last_trade)}</span></div>}
        {(h.lives ?? 1) > 1 && h.first_trade && <div className="name">Ticker reused: this is the company trading {fd(h.first_trade).slice(-4)}–{h.delisted && h.last_trade ? fd(h.last_trade).slice(-4) : "now"}</div>}
      </div>
      <label className="input num">
        <span className="sr-only">Weight for {h.symbol}</span>
        <input inputMode="decimal" defaultValue={h.weight.toFixed(h.weight % 1 ? 2 : 0)} key={`${h.id}-${rev}`}
          onChange={(e) => onWeight(i, parseFloat(e.target.value) || 0)} onBlur={(e) => { e.currentTarget.value = (parseFloat(e.currentTarget.value) || 0).toFixed(2).replace(/\.?0+$/, ""); }} />
        <span className="affix">%</span>
      </label>
      <button className="icon-btn remove" aria-label={`Remove ${h.symbol}`} onClick={() => onRemove(i)}><Icon name="xmark" /></button>
      {note}
    </div>
  );
}

export function Builder({ form, setForm, meta, rev, dataNote, banner, why, running, onRun, onOpenSearch, onPreset, onCustom, customOpen, setCustomOpen, sessionsNote, onQuick }: {
  form: Form; setForm: (f: Form) => void; meta: Meta; rev: number; dataNote: string; banner: { title: string; body: string } | null; why: string | null;
  running: boolean; onRun: () => void; onOpenSearch: (m: "holding" | "bench") => void; onPreset: (p: Period) => void;
  onCustom: (from: string, to: string) => void; customOpen: boolean; setCustomOpen: (v: boolean) => void; sessionsNote: React.ReactNode;
  onQuick: (k: string) => void;
}) {
  const [showAll, setShowAll] = useState(false);
  const n = form.holdings.length, full = n >= meta.limits.max_holdings, t = totalWeight(form.holdings), off = weightsOff(form.holdings);
  const shown = showAll || n <= 8 ? form.holdings : form.holdings.slice(0, 6);
  const spec = meta.strategies.find((s) => s.key === form.strategy) ?? meta.strategies[0];
  const stratSum = spec.params.length
    ? `${spec.label} ${spec.params.map((p) => (p.choices?.find((c) => c.value === (form.sparams[p.name] ?? String(p.default)))?.label ?? form.sparams[p.name]).toLowerCase()).join(" ")}`
    : spec.label;
  const setHolding = (i: number, weight: number) => setForm({ ...form, holdings: form.holdings.map((h, j) => (j === i ? { ...h, weight } : h)) });
  const [bpsError, setBpsError] = useState<{ fee?: string; slip?: string; amount?: string }>({});

  return (
    <>
      <h1 className="page-title">New simulation</h1>
      <p className="lede">{dataNote}</p>
      {banner && <div className="banner error" role="alert"><Icon name="link" /><strong>{banner.title}</strong><p>{banner.body}</p></div>}

      <section className="sec" aria-labelledby="h-port">
        <div className="sec-head"><h2 id="h-port">Portfolio</h2><span className={`count${full ? " full" : ""}`}>{n} / {meta.limits.max_holdings}</span></div>
        <button className={`input search-trigger${full ? " disabled" : ""}`} onClick={() => !full && onOpenSearch("holding")} aria-disabled={full || undefined}>
          <Icon name="search" /><span>{full ? `${meta.limits.max_holdings} is the most one run can hold` : "Add a stock by symbol or name"}</span>
        </button>
        {n ? (
          <>
            <div className="holdings">
              {shown.map((h) => { const i = form.holdings.indexOf(h); return (
                <HoldingRow key={h.id} h={h} i={i} form={form} rev={rev} onWeight={setHolding}
                  onRemove={(k) => setForm({ ...form, holdings: form.holdings.filter((_, j) => j !== k) })} />); })}
              {shown.length < n && <div className="holdings-more"><button className="text-btn" onClick={() => setShowAll(true)}>Show all {n}</button></div>}
            </div>
            <div className="weights-bar">
              <button className="btn btn-secondary" onClick={() => setForm({ ...form, holdings: equalise(form.holdings) })}><Icon name="percentage" />Equal weights</button>
              <div className={`total${off ? " off" : ""}`} aria-live="polite"><Icon name={off ? "warning-triangle" : "check"} /><span>{t.toFixed(t % 1 ? (Math.abs(t * 10 - Math.round(t * 10)) < 1e-6 ? 1 : 2) : 0)}%</span></div>
            </div>
            {off && <p className="help warn weights-msg">{t < 100 ? `${(100 - t).toFixed(2).replace(/\.?0+$/, "")}% not assigned yet.` : `${(t - 100).toFixed(2).replace(/\.?0+$/, "")}% over.`} Adjust a weight or tap Equal weights.</p>}
          </>
        ) : (
          <div className="empty-holdings">
            <h3>Start with a stock</h3>
            <p className="help">Search by symbol or company name. Delisted companies are in here too, so a test shows what really happened to them.</p>
            <div className="quick">{Object.entries(QUICK).map(([k, q]) => <button key={k} className="btn btn-secondary" onClick={() => onQuick(k)}>{q.label}</button>)}</div>
          </div>
        )}
        <div className="field" style={{ marginTop: "var(--space-6)" }}>
          <label className="label" htmlFor="amt">Starting amount</label>
          <label className={`input num amount${bpsError.amount ? " invalid" : ""}`}><span className="affix">$</span>
            <input id="amt" inputMode="numeric" defaultValue={num(form.amount)} key={`amt-${rev}`}
              onChange={(e) => {
                const v = Number(e.target.value.replace(/[,\s$]/g, ""));
                const ok = Number.isFinite(v) && v >= meta.limits.min_amount && v <= meta.limits.max_amount;
                setBpsError((b) => ({ ...b, amount: ok ? undefined : `Between $${num(meta.limits.min_amount)} and $${num(meta.limits.max_amount)}.` }));
                if (ok) setForm({ ...form, amount: v });
              }} />
          </label>
          {bpsError.amount && <p className="help err">{bpsError.amount}</p>}
        </div>
      </section>

      <section className="sec" aria-labelledby="h-per">
        <div className="sec-head"><h2 id="h-per">Period</h2></div>
        <div className="seg" role="group" aria-label="Period">
          {PERIODS.map((p) => <button key={p} aria-pressed={form.period === p} onClick={() => onPreset(p)}>{p}</button>)}
        </div>
        {customOpen && (
          <div className="custom-dates">
            <div className="field"><label className="label" htmlFor="from">From</label>
              <label className="input"><input id="from" type="date" min={meta.first_session} max={meta.last_session} value={form.from}
                onChange={(e) => e.target.value && onCustom(e.target.value, form.to)} /></label></div>
            <div className="field"><label className="label" htmlFor="to">To</label>
              <label className="input"><input id="to" type="date" min={meta.first_session} max={meta.last_session} value={form.to}
                onChange={(e) => e.target.value && onCustom(form.from, e.target.value)} /></label></div>
          </div>
        )}
        <div className="range-readout">
          <span className="dates">{sessionsNote}</span>
          <button className="text-btn" onClick={() => setCustomOpen(!customOpen)}>{customOpen ? "Use a preset" : <><Icon name="calendar" />Custom dates</>}</button>
        </div>
      </section>

      <details className="options">
        <summary><h2>Options</h2><span className="sum">{joinMeta([stratSum, `vs ${form.bench.symbol}`, `${form.fee}+${form.slip} bps`])}</span><Icon name="nav-arrow-down" /></summary>
        <div className="body">
          <div className="field"><span className="label">Strategy</span>
            <div className="choice-list" role="radiogroup" aria-label="Strategy">
              {meta.strategies.map((s) => (
                <div key={s.key} className="choice" role="radio" tabIndex={0} aria-checked={form.strategy === s.key}
                  onClick={() => setForm({ ...form, strategy: s.key, fill: s.allows_close_fill ? form.fill : "open" })}
                  onKeyDown={(e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); setForm({ ...form, strategy: s.key, fill: s.allows_close_fill ? form.fill : "open" }); } }}>
                  <span className="dot" /><span className="t">{s.label}</span><span className="d">{s.description}</span>
                  {form.strategy === s.key && s.params.length > 0 && (
                    <div className="params" onClick={(e) => e.stopPropagation()}>
                      {s.params.map((p) => {
                        const val = form.sparams[p.name] ?? String(p.default);
                        const set = (v: string) => setForm({ ...form, sparams: { ...form.sparams, [p.name]: v } });
                        return p.kind === "choice" ? (
                          <div key={p.name} className="seg sans small" role="radiogroup" aria-label={p.label}>
                            {p.choices!.map((c) => <button key={c.value} role="radio" aria-checked={val === c.value} onClick={() => set(c.value)}>{c.label}</button>)}
                          </div>
                        ) : (
                          <div key={p.name} className="field"><label className="label" htmlFor={`sp-${p.name}`}>{p.label}</label>
                            <label className="input num"><input id={`sp-${p.name}`} inputMode="decimal" defaultValue={val} onChange={(e) => set(e.target.value)} /></label></div>
                        );
                      })}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
          <div className="field"><span className="label">Compare with</span>
            <div className="bench input" role="button" tabIndex={0} onClick={() => onOpenSearch("bench")} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpenSearch("bench"); } }}>
              <Icon name="search" /><span className="sym">{form.bench.symbol}</span>
              <span className="muted" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", fontSize: 14 }}>{form.bench.name ?? ""}</span>
            </div>
          </div>
          <div className="pair">
            <div className="field"><label className="label" htmlFor="fees">Fees</label>
              <label className={`input num${bpsError.fee ? " invalid" : ""}`}><input id="fees" inputMode="decimal" defaultValue={form.fee}
                onChange={(e) => { const v = Number(e.target.value); const ok = e.target.value.trim() !== "" && v >= 0 && v <= meta.limits.max_bps; setBpsError((b) => ({ ...b, fee: ok ? undefined : "0 to " + meta.limits.max_bps })); if (ok) setForm({ ...form, fee: v }); }} /><span className="affix">bps</span></label></div>
            <div className="field"><label className="label" htmlFor="slip">Slippage</label>
              <label className={`input num${bpsError.slip ? " invalid" : ""}`}><input id="slip" inputMode="decimal" defaultValue={form.slip}
                onChange={(e) => { const v = Number(e.target.value); const ok = e.target.value.trim() !== "" && v >= 0 && v <= meta.limits.max_bps; setBpsError((b) => ({ ...b, slip: ok ? undefined : "0 to " + meta.limits.max_bps })); if (ok) setForm({ ...form, slip: v }); }} /><span className="affix">bps</span></label></div>
          </div>
          <p className="help" style={{ marginTop: "calc(var(--space-4) * -1)" }}>Charged on every buy and sell. 100 bps = 1%.{(bpsError.fee || bpsError.slip) && <span className="err"> Use 0 to {meta.limits.max_bps}.</span>}</p>
          {spec.allows_close_fill ? (
            <div className="field"><span className="label">Trades fill at</span>
              <div className="seg sans" role="radiogroup" aria-label="Trades fill at">
                <button role="radio" aria-checked={form.fill === "open"} onClick={() => setForm({ ...form, fill: "open" })}>Next open</button>
                <button role="radio" aria-checked={form.fill === "close"} onClick={() => setForm({ ...form, fill: "close" })}>Same-day close</button>
              </div>
              {form.fill === "close" && <p className="help">Fills at the close that produced the decision. Fine here, where weights are fixed; a strategy that reacts to prices always fills at the next open.</p>}
            </div>
          ) : <p className="help">{spec.label} reacts to prices, so its trades fill at the next open.</p>}
        </div>
      </details>

      <div className="actionbar">
        {why && <p className="why"><Icon name="info-circle" size={16} /><span>{why}</span></p>}
        <button className="btn btn-primary btn-block" onClick={onRun} disabled={!!why || running}>
          {running ? <><span className="spinner" aria-hidden="true" />Running…</> : "Run simulation"}
        </button>
      </div>
    </>
  );
}
