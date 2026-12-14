"use client";
import { useEffect, useRef, useState } from "react";
import type { SecurityInfo } from "@/lib/types";
import { searchSymbols } from "@/lib/api";
import { fd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { Icon } from "./Icon";

/** Full-screen sheet on phones, popover on desktop (CSS decides). Debounced 150 ms; results come from the API ranked
 *  exact symbol, prefix, then name, with listed and delisted mixed in. */
export function SearchSheet({ mode, have, full, onPick, onClose }: {
  mode: "holding" | "bench"; have: Set<string>; full: boolean; onPick: (s: SecurityInfo) => void; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<{ total: number; results: SecurityInfo[] } | null>(null);
  const [err, setErr] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const blocked = mode === "holding" && full;

  useEffect(() => { input.current?.focus(); }, []);
  useEffect(() => {
    const term = q.trim();
    if (!term) { setRes(null); setErr(false); return; }
    const ctl = new AbortController();
    const t = setTimeout(async () => {
      try { setRes(await searchSymbols(term, ctl.signal)); setErr(false); setActive(0); }
      catch (e) { if ((e as Error).name !== "AbortError") setErr(true); }
    }, 150);
    return () => { clearTimeout(t); ctl.abort(); };
  }, [q]);

  const rows = res?.results ?? [];
  const disabled = (s: SecurityInfo) => (mode === "holding" && have.has(s.id)) || blocked;
  const choose = (s: SecurityInfo) => { if (!disabled(s)) onPick(s); };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") { e.preventDefault(); onClose(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(rows.length - 1, a + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(0, a - 1)); }
    else if (e.key === "Enter" && rows[active]) { e.preventDefault(); choose(rows[active]); }
    else if (e.key === "Tab") { // keep focus inside the dialog
      const f = root.current?.querySelectorAll<HTMLElement>("input, button:not([aria-disabled='true'])");
      if (!f?.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  };

  return (
    <>
      <div className="sheet-backdrop" onClick={onClose} style={{ display: "block" }} />
      <div className="sheet" ref={root} role="dialog" aria-modal="true" aria-label={mode === "bench" ? "Choose a benchmark" : "Add a stock"} onKeyDown={onKey}>
        <div className="sheet-head">
          <label className="input"><Icon name="search" />
            <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Symbol or company name" autoComplete="off"
              autoCapitalize="characters" spellCheck={false} aria-label="Search symbol or company name" maxLength={40} />
          </label>
          <button className="text-btn cancel" onClick={onClose}>Cancel</button>
        </div>
        {blocked && <p className="sheet-note full"><Icon name="warning-triangle" size={16} /><span>Your portfolio has 50 stocks, the most one run can hold. Remove one to add another.</span></p>}
        {res && res.total > 0 && <p className="sheet-note">{joinMeta([`${res.total.toLocaleString("en-US")} match${res.total === 1 ? "" : "es"}${res.total > rows.length ? `, showing ${rows.length}` : ""}`, "listed and delisted"])}</p>}
        <div className="sheet-list">
          {!q.trim() && <p className="sheet-note">Try a symbol like <span className="mono">NVDA</span> or a name like <em>costco</em>.</p>}
          {err && <p className="sheet-note">Search isn&apos;t reachable right now. Check your connection and try again.</p>}
          {res && !rows.length && !err && (
            <div className="no-match"><h3>No match for &ldquo;{q.trim()}&rdquo;</h3><p className="help">The data covers Nasdaq listings since 2016. Check the spelling, or try the company name.</p></div>
          )}
          {rows.map((s, i) => {
            const added = mode === "holding" && have.has(s.id);
            return (
              <button key={s.id} className={`result-row${i === active ? " kbd" : ""}`} aria-disabled={disabled(s) || undefined} onClick={() => choose(s)}>
                <span className="sym">{s.symbol}</span>
                <span style={{ minWidth: 0, display: "grid", gap: 2 }}>
                  <span className="name">{s.name ?? "Name not in the data"}</span>
                  <span>
                    {joinMeta([
                      s.delisted
                        ? <span className="tag tag-delisted">Delisted {fd(s.delist_date ?? s.last_trade)}</span>
                        : <span className="sub">Data from {fd(s.first_trade)}</span>,
                      s.lives > 1 && <span className="sub">{fd(s.first_trade).slice(-4)}–{s.delisted ? fd(s.last_trade).slice(-4) : "now"}</span>,
                      s.delisted && s.successor_symbol && <span className="sub">now {s.successor_symbol}</span>,
                    ])}
                  </span>
                </span>
                <span className="end">{added ? <span className="added"><Icon name="check" /></span> : blocked ? null : <Icon name="plus" />}</span>
              </button>
            );
          })}
        </div>
      </div>
    </>
  );
}
