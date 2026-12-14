"use client";
import { useEffect, useRef, useState } from "react";
import type { PaperState } from "@/lib/paper";
import { amountText, amountValue, cleanAmount, etDay, etWhen, startLabel, startPaper, startView } from "@/lib/paper";
import { fd, usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { Icon } from "./Icon";

/** Start paper trading, after Settings on /options. Idle button -> amount panel (default and floor = the strategy's minimum, cap =
 *  free cash) -> "Start with $X". Spec: design/paper/spec.md section 2. */
export function StartBlock({ code, label, state, onStarted, onRefresh, onSignedOut }: {
  code: string; label: string; state: PaperState | null; onStarted: () => void; onRefresh: () => void; onSignedOut: () => void;
}) {
  const view = startView(state, code);
  const [open, setOpen] = useState(false);
  const [digits, setDigits] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const opener = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const wasOpen = useRef(false);
  const sending = useRef(false); // one Start at a time, whatever the taps do before React redraws

  // the panel takes focus when it opens (the amount); closing it returns focus to the button that opened it
  useEffect(() => {
    if (open) { input.current?.focus(); input.current?.select(); } else if (wasOpen.current) opener.current?.focus();
    wasOpen.current = open;
  }, [open]);

  useEffect(() => { if (open && !busy && error) input.current?.focus(); }, [open, busy, error]); // a failed Start: the disabled input dropped focus, give it back

  const sec = (children: React.ReactNode) => <section className="start-sec" aria-label="Paper trading">{children}</section>;
  if (view.kind === "hidden") return null;
  if (view.kind === "running") {
    const b = view.book, today = etDay(new Date().toISOString());
    const text = b.status === "stopping"
      ? joinMeta(["Stopping", b.stopping_at ? `closes ${etWhen(b.stopping_at, today).includes(",") ? "" : "at "}${etWhen(b.stopping_at, today)}` : ""])
      : joinMeta([`Running since ${fd(etDay(b.started))}`, usd(b.value ?? b.allocated)]);
    return sec(<a className="start-fact link" href={`/options/paper#${code}`}><span>{text}</span><Icon name="nav-arrow-right" size={16} /></a>);
  }
  if (view.kind === "paused") {
    const why = view.why === "sync" ? "Out of sync with Alpaca \u00b7 Start paused"
      : view.why === "reinit" ? "Paper account reset \u00b7 Start paused"
      : view.why === "trader" ? "Trader not reporting \u00b7 Start paused"
      : view.why === "unavailable" ? "Not available"
      : `Needs ${usd(view.min ?? 0)} \u00b7 ${usd(view.free ?? 0)} free`;
    const parts = why.split(" \u00b7 ");
    return sec(<>
      <button className="btn btn-secondary btn-block start-open" disabled>Start paper trading</button>
      {view.why === "reinit"
        ? <a className="start-why link" href="/options/paper"><span>{joinMeta(parts)}</span><Icon name="nav-arrow-right" size={16} /></a>
        : <p className="start-why">{joinMeta(parts)}</p>}
    </>);
  }

  const { min, free } = view;
  if (!open) {
    return sec(<button ref={opener} className="btn btn-secondary btn-block start-open" aria-expanded="false"
      onClick={() => { setDigits(String(min)); setError(""); setOpen(true); }}>Start paper trading</button>);
  }
  const amount = amountValue(digits), low = amount < min, high = amount > free, bad = low || high;
  const close = () => { if (!busy) { setOpen(false); setError(""); } };
  const go = async () => {
    if (bad || busy || sending.current) return;
    sending.current = true; setBusy(true); setError("");
    const r = await startPaper(code, amount);
    sending.current = false; setBusy(false);
    if (r.ok) { setOpen(false); onStarted(); return; }
    if (r.kind === "signin") { onSignedOut(); return; }
    setError(r.message);
    onRefresh(); // the minimum or the free cash may have moved: look again
  };
  return sec(
    <div className="start-panel" role="group" aria-label={`Start ${label}`}
      onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); close(); } }}>
      <div className="field"><label className="label" htmlFor="amt">Amount</label>
        <div className={`input num amount${bad ? " invalid" : ""}${busy ? " disabled" : ""}`}><span className="affix">$</span>
          <input id="amt" ref={input} inputMode="numeric" autoComplete="off" value={amountText(digits)} aria-invalid={bad} disabled={busy}
            onChange={(e) => { setDigits(cleanAmount(e.target.value)); setError(""); }}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void go(); } }} />
        </div>
      </div>
      <p className="start-bounds">
        {joinMeta([
          <button key="min" type="button" className={low ? "off" : ""} disabled={busy} onClick={() => setDigits(String(min))}>Min {usd(min)}</button>,
          <button key="free" type="button" className={high ? "off" : ""} disabled={busy} onClick={() => setDigits(String(free))}>Free {usd(free)}</button>,
        ])}
      </p>
      <div className="start-actions">
        <button className={`btn btn-primary${busy ? " busy" : ""}`} disabled={bad || busy} aria-busy={busy || undefined} onClick={() => void go()}>
          {busy ? <><span className="spinner" aria-hidden="true" />Starting&hellip;</> : bad ? "Start" : startLabel(amount)}
        </button>
        {!busy && <button className="text-btn" onClick={close}>Cancel</button>}
      </div>
      {error && <p className="start-why" role="alert">{error}</p>}
    </div>,
  );
}
