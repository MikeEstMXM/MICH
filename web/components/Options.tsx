"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { OptionsMeta, OptionsResult, Selection } from "@/lib/options";
import { getOptionsMeta, getOptionsResult, OptionsError, pickStrategy, resolveSelection, hasResult } from "@/lib/options";
import type { Saved } from "@/lib/compose";
import { getSaved } from "@/lib/compose";
import { savedFacts } from "@/lib/compose-draft";
import { codeLine } from "@/lib/meta";
import type { PaperState } from "@/lib/paper";
import { getPaperState } from "@/lib/paper";
import { useTheme } from "@/lib/useTheme";
import { Icon } from "./Icon";
import { OptionsBar } from "./OptionsBar";
import { Loading, Panel, type Failure } from "./OptionsPanels";
import { OptionsResults } from "./OptionsResults";
import { PeriodSwitch, StrategyList, pageChipLabel } from "./OptionsPicker";
import { SignOff } from "./SignOff";
import { StartBlock } from "./StartBlock";

const SAVED = "mich-options";
const MATCHED_POLL_MS = 5000; // while the SPY rows of a QQQ page are still being run for its window
const SLOW_MS = 250; // a result that takes longer than this gets the skeleton; until then the previous one stays

function Skeleton() {
  return (
    <div aria-busy="true" style={{ marginTop: "var(--space-6)" }}>
      <div className="skel" style={{ height: 20, width: "60%" }} />
      <div className="skel" style={{ height: 48, width: "45%", marginTop: "var(--space-2)" }} />
      <div className="skel" style={{ height: "var(--sim-chart-h)", marginTop: "var(--space-6)" }} />
      <div className="stats">{[0, 1, 2, 3].map((i) => <div className="stat" key={i}><div className="skel" style={{ height: 14, width: "60%" }} /><div className="skel" style={{ height: 26, width: "70%", marginTop: 8 }} /></div>)}</div>
    </div>
  );
}

function readSaved(): { s?: unknown; p?: unknown } | null {
  try { return JSON.parse(localStorage.getItem(SAVED) ?? "null"); } catch { return null; }
}

export function Options() {
  const [meta, setMeta] = useState<OptionsMeta | null>(null);
  const [fail, setFail] = useState<Failure | null>(null);
  const [sel, setSel] = useState<Selection | null>(null);
  const [shown, setShown] = useState<{ key: string; data: OptionsResult } | null>(null);
  const [slow, setSlow] = useState(false);
  const [resFail, setResFail] = useState<Failure | null>(null);
  const [log, setLog] = useState(false);
  const [sheet, setSheet] = useState(false);
  const [wide, setWide] = useState(false);
  const [theme, flipTheme] = useTheme();
  const [paper, setPaper] = useState<PaperState | null>(null); // null until it arrives, and when the paper API is down: no Start block then
  const [toast, setToast] = useState<string | null>(null);
  const [saved, setSaved] = useState<Saved[]>([]); // the saved strategies with their specs, fetched when one is on screen
  const cache = useRef(new Map<string, OptionsResult>());
  const titleBtn = useRef<HTMLButtonElement>(null);
  const sheetRoot = useRef<HTMLDivElement>(null);

  // ---- first load: the list of strategies and periods -------------------------------------------------------------
  const boot = useCallback(async () => {
    setFail(null);
    try {
      const m = await getOptionsMeta();
      setMeta(m);
      const q = new URLSearchParams(location.search);
      setSel(resolveSelection(m, { s: q.get("s"), p: q.get("p") }, readSaved()));
    } catch (e) { setFail(e instanceof OptionsError ? e.kind : "offline"); }
  }, []);
  useEffect(() => { void boot(); }, [boot]);

  // ---- paper trading state for the Start block: once per visit (after meta, nothing waits for it), again after a Start --------------
  const loadPaper = useCallback(async () => {
    try { setPaper(await getPaperState()); } catch (e) {
      if (e instanceof OptionsError && e.kind === "signin") setFail("signin");
      else setPaper(null); // paper API down or unconfigured: the backtest still works, the block is left out
    }
  }, []);
  useEffect(() => { if (meta) void loadPaper(); }, [meta, loadPaper]);
  const startedSoon = useCallback(() => { void loadPaper(); setTimeout(() => void loadPaper(), 3000); setTimeout(() => void loadPaper(), 10000); setToast("Started"); }, [loadPaper]);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 2200); return () => clearTimeout(t); }, [toast]);

  // ---- a result: from memory if seen, else fetched; the previous one stays up until the new one is in --------------
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!meta || !sel) return;
    const key = `${sel.s}|${sel.p}|${meta.strategies.find((x) => x.key === sel.s)?.spec_hash ?? ""}`; // a saved strategy that was overwritten has new results under the same id
    setResFail(null);
    const hit = cache.current.get(key);
    if (hit) { setShown({ key, data: hit }); setSlow(false); return; }
    if (!hasResult(meta, sel.s, sel.p)) { setShown(null); return; }
    const ctl = new AbortController();
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    getOptionsResult(sel, ctl.signal).then((data) => {
      if (ctl.signal.aborted) return;
      cache.current.set(key, data);
      setShown({ key, data }); setSlow(false);
    }).catch((e) => {
      if (ctl.signal.aborted || (e as Error).name === "AbortError") return;
      const kind = e instanceof OptionsError ? e.kind : "offline";
      if (kind === "signin") setFail("signin"); // the session lapsed mid-visit: the page is just the panel, as on a cold load
      else setResFail(kind);
      setSlow(false);
    }).finally(() => clearTimeout(timer));
    return () => { ctl.abort(); clearTimeout(timer); setSlow(false); };
  }, [meta, sel, retry]);

  // ---- a saved strategy whose period is still being run: look again until it lands (the page shows the skeleton meanwhile) ----
  const strategy = meta && sel ? meta.strategies.find((x) => x.key === sel.s) : undefined;
  const thisRun = strategy?.runs?.[sel?.p ?? ""]; // this period's own run: a failed one is final even while the others are still going
  // a poll that finds nothing new keeps the meta object it has: the effects that key on it (the result fetch, the paper state) must not restart every few seconds
  const keepIfSame = useCallback((m: OptionsMeta) => setMeta((prev) => (prev && JSON.stringify(prev) === JSON.stringify(m) ? prev : m)), []);
  const waiting = !!(meta && sel && strategy?.mine && !hasResult(meta, sel.s, sel.p) && thisRun !== "failed" && Object.values(strategy?.runs ?? {}).some((r) => r !== "failed" && r !== "done"));
  useEffect(() => {
    if (!waiting) return;
    const t = setInterval(() => { getOptionsMeta().then(keepIfSame).catch((e) => { if (e instanceof OptionsError && e.kind === "signin") setFail("signin"); }); }, 3000);
    return () => clearInterval(t);
  }, [waiting]);
  // ---- the picker's window-matched numbers (SPY rows on a QQQ page) are still being run: look again until they land ----
  const matchedPending = (meta?.matched_pending ?? 0) > 0;
  useEffect(() => {
    if (!matchedPending) return;
    const t = setInterval(() => { getOptionsMeta().then(keepIfSame).catch((e) => { if (e instanceof OptionsError && e.kind === "signin") setFail("signin"); }); }, MATCHED_POLL_MS);
    return () => clearInterval(t);
  }, [matchedPending]);
  const runFailed = !!(meta && sel && strategy?.mine && !hasResult(meta, sel.s, sel.p) && !waiting);
  // the spec of a saved strategy (for its Settings): fetched once per version of it
  const mineKey = strategy?.mine ? strategy.key : null, mineHash = strategy?.spec_hash;
  useEffect(() => {
    if (!mineKey) return;
    const ctl = new AbortController();
    getSaved(ctl.signal).then((r) => { if (!ctl.signal.aborted) setSaved(r.strategies); }).catch(() => { /* the facts just stay empty */ });
    return () => ctl.abort();
  }, [mineKey, mineHash]);
  const shownStrategy = meta && shown ? meta.strategies.find((x) => x.key === shown.data.strategy.key) : undefined; // what is on screen can trail the pick
  const shownSaved = shownStrategy?.mine ? saved.find((x) => x.id === shownStrategy.key && x.spec_hash === shownStrategy.spec_hash) : undefined;

  // ---- URL and saved pick follow the selection (not while the sheet is open: Back is closing it) -------------------
  useEffect(() => {
    if (!sel || sheet) return;
    history.replaceState(history.state, "", `?${new URLSearchParams({ s: sel.s, p: sel.p }).toString()}`);
    try { localStorage.setItem(SAVED, JSON.stringify(sel)); } catch { /* private mode */ }
  }, [sel, sheet]);

  // ---- the sheet (phone only): it is a history entry, so the back gesture closes it; Esc too; focus stays inside and returns to the title ----
  useEffect(() => {
    const mq = matchMedia("(min-width: 960px)");
    const on = () => setWide(mq.matches);
    on(); mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  useEffect(() => {
    if (history.state?.sheet) history.replaceState({ ...history.state, sheet: false }, ""); // a reload keeps the entry's state
    const onPop = () => setSheet(!!history.state?.sheet);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const open = sheet && !wide;
  const wasOpen = useRef(false);
  useEffect(() => {
    document.body.dataset.view = "results";
    document.body.classList.add("opt-page");
    document.body.classList.toggle("search-open", open);
    if (open) {
      const root = sheetRoot.current;
      (root?.querySelector<HTMLElement>("[aria-current=true]") ?? root?.querySelector<HTMLElement>(".strat-row"))?.focus();
    } else if (wasOpen.current) titleBtn.current?.focus();
    wasOpen.current = open;
    return () => { document.body.classList.remove("search-open"); };
  }, [open]);
  const openSheet = () => { history.pushState({ sheet: true }, "", location.href); setSheet(true); };
  const closeSheet = useCallback(() => { if (history.state?.sheet) history.back(); else setSheet(false); }, []);
  useEffect(() => { if (wide && sheet) closeSheet(); }, [wide, sheet, closeSheet]); // resized past the phone layout with the sheet open
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); closeSheet(); return; }
      if (e.key !== "Tab") return;
      const root = sheetRoot.current;
      const f = root?.querySelectorAll<HTMLElement>("button:not([disabled])");
      if (!root || !f?.length) return;
      const first = f[0], last = f[f.length - 1], at = document.activeElement;
      if (!root.contains(at) || (e.shiftKey && at === first) || (!e.shiftKey && at === last)) { e.preventDefault(); (e.shiftKey && root.contains(at) ? last : first).focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, closeSheet]);

  const pickS = (s: string) => { if (meta && sel) setSel(pickStrategy(meta, sel, s)); if (open) closeSheet(); };
  const pickP = (p: string) => { if (sel) setSel({ s: sel.s, p }); };

  const failure = fail ?? null;

  return (
    <>
      <OptionsBar current="backtest" theme={theme} flipTheme={flipTheme} />
      <div className="app">
        {meta && sel && !failure && (
          <aside className="view builder picker" aria-label="Choose a strategy">
            <div className="field"><span className="label">Period</span><PeriodSwitch meta={meta} sel={sel} onPick={pickP} /></div>
            <div className="field"><StrategyList meta={meta} sel={sel} firstColumn="Strategy" onPick={pickS} /></div>
          </aside>
        )}
        <section className="view results" aria-label="Results" aria-live="polite">
          {failure && <Panel kind={failure} onRetry={() => void boot()} />}
          {!failure && !meta && <Loading />}
          {!failure && meta && sel && strategy && (
            <>
              <div className="opt-head">
                {wide ? (
                  <div className="strat-title"><span className="nm">{strategy.label}</span><span className="code">{strategy.mine ? codeLine(strategy.code_line ?? "") : strategy.key}</span></div>
                ) : (
                  <button ref={titleBtn} className="strat-title" aria-haspopup="dialog" onClick={openSheet}>
                    <span className="nm">{strategy.label}</span><Icon name="nav-arrow-down" /><span className="code">{strategy.mine ? codeLine(strategy.code_line ?? "") : strategy.key}</span>
                  </button>
                )}
                <PeriodSwitch meta={meta} sel={sel} onPick={pickP} />
              </div>
              {resFail ? <Panel kind={resFail} onRetry={() => setRetry((n) => n + 1)} />
                : waiting ? <Skeleton />
                : runFailed ? <p className="start-why">This period did not run</p>
                : slow || !shown ? (slow ? <Skeleton /> : null)
                : <OptionsResults result={shown.data} strategy={shownStrategy ?? strategy} log={log} setLog={setLog}
                  mine={shownStrategy?.mine ? { id: shownStrategy.key, sentence: shownStrategy.description, facts: shownSaved ? savedFacts(shownSaved.spec) : [] } : null}
                  start={shownStrategy?.mine ? undefined : <StartBlock key={shown.data.strategy.key} code={shown.data.strategy.key} label={shown.data.strategy.label} state={paper} onStarted={startedSoon} onRefresh={() => void loadPaper()} onSignedOut={() => setFail("signin")} />} />}
            </>
          )}
        </section>
        <SignOff />
      </div>
      {open && meta && sel && (
        <div className="sheet" ref={sheetRoot} role="dialog" aria-modal="true" aria-label="Choose a strategy" tabIndex={-1}>
          <div className="sheet-head"><h2>Strategy</h2><button className="icon-btn" aria-label="Close" onClick={closeSheet}><Icon name="xmark" /></button></div>
          <div className="sheet-list"><StrategyList meta={meta} sel={sel} firstColumn={pageChipLabel(meta, sel, sel.p)} onPick={pickS} /></div>
        </div>
      )}
      {toast && <div className="toast show" role="status">{toast}</div>}
    </>
  );
}
