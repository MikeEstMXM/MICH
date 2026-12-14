"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import type { OptionsParam } from "@/lib/options";
import type { PaperBook } from "@/lib/paper";
import { etDay, etWhen, figures, openPositions, positionRows, settingsFacts, stopPaper, tradeRows } from "@/lib/paper";
import { cls, fd, fdm, pct, usd, usdS, MINUS } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { PaperChart } from "./Charts";
import { ConfirmPanel } from "./ConfirmPanel";
import { Icon } from "./Icon";

const qtyText = (q: number) => (q < 0 ? MINUS + Math.abs(q) : q > 0 ? "+" + q : "0");

/** One running strategy: laid out like a backtest result (title, headline, growth chart), then positions, recent trades,
 *  the settings it started with, and Stop. Spec: design/paper/spec.md section 3. */
export function PaperStrategy({ book, id, dup, params, onStopped, onSignedOut }: {
  book: PaperBook; id: string; dup: boolean; params: OptionsParam[] | undefined; onStopped: () => void; onSignedOut: () => void;
}) {
  const today = etDay(new Date().toISOString());
  const f = useMemo(() => figures(book), [book]);
  const isNew = book.status === "new", stopping = book.status === "stopping";
  const startDay = etDay(book.started);
  const [cursor, setCursor] = useState<number | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false); // the trader took the Stop; the button stays away until the book says so too
  const sending = useRef(false);
  const [error, setError] = useState("");
  const stopBtn = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => { if (!confirm && wasOpen.current) stopBtn.current?.focus(); wasOpen.current = confirm; }, [confirm]);

  const rows = positionRows(book, today), trades = tradeRows(book);
  const facts = params && params.length ? settingsFacts(book.settings, params) : [];
  const n = f.series ? f.series.dates.length : 0, k = Math.min(cursor ?? n - 1, n - 1);
  const inYear = f.lastDate.slice(0, 4) === startDay.slice(0, 4);
  const left = openPositions(book);
  const tag = dup ? ` (${fdm(startDay)})` : ""; // two books of one strategy are told apart by their start day
  const stopAt = book.stopping_at ? etWhen(book.stopping_at, today) : "";

  const doStop = async () => {
    if (sending.current) return;
    sending.current = true; setBusy(true); setError("");
    const r = await stopPaper(book.id);
    sending.current = false; setBusy(false);
    if (r.ok) { setConfirm(false); setSent(true); onStopped(); return; }
    if (r.kind === "signin") { onSignedOut(); return; }
    setError(r.message);
  };

  return (
    <section className="paper-strat" id={id} aria-label={book.label + tag}>
      <div className="strat-title"><span className="nm">{book.label}</span><span className="code">{dup ? joinMeta([book.code, `from ${fdm(startDay)}`]) : book.code}</span></div>
      <div className="headline">
        <p className="meta">{isNew
          ? joinMeta([usd(book.allocated), `started ${fd(startDay)}`])
          : joinMeta([usd(book.allocated), `${inYear ? fdm(startDay) : fd(startDay)} \u2192 ${fd(f.lastDate)}`])}</p>
        <p className="big">{usd(f.value)}</p>
        <p className="delta">
          {f.ret != null && f.spy != null
            ? <><span className={cls(f.ret)}>{pct(f.ret)}</span><span className="vs">SPY {pct(f.spy)}</span></>
            : book.next_run ? <span className="first">First run {etWhen(book.next_run, "")}</span> : null}
        </p>
      </div>
      {f.series && (
        <section className="chart-block" aria-label="Growth since start">
          <div className="chart-top">
            <div className="readout">
              <span className={`date${cursor != null ? " live" : ""}`}>{cursor != null ? fd(f.series.dates[k]) : joinMeta(["Close", fd(f.series.dates[n - 1])])}</span>
              <div className="legend">
                <span className="item"><span className="swatch" /><span className="lbl">Strategy</span>{usd(f.series.nav[k])}</span>
                <span className="item"><span className="swatch b" /><span className="lbl">SPY</span>{usd(f.series.spy[k])}</span>
              </div>
            </div>
          </div>
          <PaperChart key={book.id} data={{ dates: f.series.dates, nav: f.series.nav, spy: f.series.spy, allocated: book.allocated }} cursor={cursor} setCursor={setCursor} label="Growth of the strategy against SPY since it started" />
        </section>
      )}
      <div className="paper-lower">
        <section className="pos-sec">
          <div className="contrib-head"><h2 className="h">Positions</h2></div>
          <table className="contrib positions">
            <thead><tr><th>Holding</th><th>Qty</th><th>Value</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className={r.cash ? "cash" : undefined}>
                  <td>{r.cash ? "Cash" : <><span className="sym">{r.name}</span>{r.sub && <span className="nm">{r.sub}</span>}</>}</td>
                  <td className="q">{r.qty == null ? "" : r.name === "SPY" && r.qty > 0 ? r.qty.toLocaleString("en-US") : qtyText(r.qty)}</td>
                  <td>{r.value == null ? "\u2014" : usd(r.value)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        {trades.length > 0 && (
          <section className="trades-sec">
            <div className="contrib-head"><h2 className="h">Recent trades</h2></div>
            <ul className="trades">
              {trades.map((t) => (
                <li className="trade" key={t.key}><span className="when">{fdm(t.date)}</span><span className="what">{t.what}<span className="sub">{t.sub}</span></span><span className="amt">{usdS(t.cash)}</span></li>
              ))}
            </ul>
          </section>
        )}
      </div>
      {facts.length > 0 && (
        <details className="options">
          <summary><h2>Settings</h2><span className="sum">As started on {fdm(startDay)}</span><Icon name="nav-arrow-down" /></summary>
          <div className="body"><dl className="facts">{facts.map((x) => <div className="fact" key={x.key}><dt>{x.label}</dt><dd>{x.value}</dd></div>)}</dl></div>
        </details>
      )}
      <div className="stop-sec">
        {stopping || sent ? (
          <p className="start-fact"><span>{joinMeta(["Stopping", stopAt ? `closes ${stopAt.includes(",") ? "" : "at "}${stopAt}` : ""])}</span></p>
        ) : confirm ? (
          <ConfirmPanel label={`Stop ${book.label}${tag}`} confirm={`Stop ${book.label}${tag}`} busyLabel={"Stopping\u2026"} busy={busy} error={error}
            what={left > 0 ? joinMeta([`Closes ${left} ${left === 1 ? "position" : "positions"}`, `about ${usd(f.value)} back to unallocated`]) : `${usd(f.value)} back to unallocated`}
            onConfirm={() => void doStop()} onCancel={() => { setConfirm(false); setError(""); }} />
        ) : (
          <button ref={stopBtn} className="btn btn-secondary" aria-expanded="false" onClick={() => { setError(""); setConfirm(true); }}>Stop</button>
        )}
      </div>
    </section>
  );
}
