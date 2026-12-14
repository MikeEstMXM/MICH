"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Limits, Preview, Saved, Spec, Template } from "@/lib/compose";
import { ComposeError, deleteStrategy, getSaved, getTemplates, previewSpec, saveStrategy } from "@/lib/compose";
import type { Dates } from "@/lib/compose-draft";
import {
  autoName, clone, DRAFT_KEY, factsOfSpec, isPct, localCurve, parseDraft, runLabel, sameSpec, setStrikePct, validDates, whyBlocked,
} from "@/lib/compose-draft";
import type { OptionsMeta } from "@/lib/options";
import { getOptionsMeta, hasResult, OptionsError } from "@/lib/options";
import { useTheme } from "@/lib/useTheme";
import { MOVES } from "@/lib/compose-draft";
import { OptionsBar } from "../OptionsBar";
import { Loading, Panel, type Failure } from "../OptionsPanels";
import { SignOff } from "../SignOff";
import { ComposeActions, type RunView } from "./ComposeActions";
import { ComposeHead } from "./ComposeHead";
import { ComposeResult, ResultSkeleton } from "./ComposeResult";
import { ConditionsBlock, HoldingBlock, LegsBlock, type Open } from "./Blocks";
import { PayoffChart, type Kink } from "./PayoffChart";
import { PeriodBlock } from "./PeriodBlock";
import { StartFrom } from "./StartFrom";
import { useOverlay } from "./useOverlay";
import { usePreview } from "./usePreview";
import { useRunner, type Finished } from "./useRunner";

const DEFAULT_PERIOD = "2010-2023";

/** /options/compose: build a strategy from rows, watch its shape and sentence follow, run it, save it. Design: design/composer/spec.md.
 *  The draft is a spec (docs/composer-spec.md) and goes to the API as it is; the API's preview supplies the sentence, the minimum, the
 *  shape and the facts. */
export function ComposePage() {
  const [theme, flipTheme] = useTheme();
  const [meta, setMeta] = useState<OptionsMeta | null>(null);
  const [templates, setTemplates] = useState<Template[]>([]);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [fail, setFail] = useState<Failure | null>(null);
  const [ready, setReady] = useState(false);

  const [view, setView] = useState<"start" | "compose">("start");
  const [spec, setSpec] = useState<Spec | null>(null); // the draft
  const [kept, setKept] = useState(false); // a draft exists to go back to from Start
  // what the draft was saved as: `base` is the draft object that was saved or loaded (clean while the draft is still that object), `hash` the API's spec hash of it
  const [saved, setSaved] = useState<{ id: string; name: string; hash: string; base: Spec | null } | null>(null);
  const [open, setOpenRaw] = useState<Open>(null);
  const [period, setPeriod] = useState(DEFAULT_PERIOD);
  const [custom, setCustom] = useState<Dates | null>(null);
  const [result, setResult] = useState<Finished | null>(null);
  const [overlayKey, setOverlayKey] = useState("");
  const [log, setLog] = useState(false);
  const [hover, setHover] = useState<string | null>(null);
  const [tmplPreviews, setTmplPreviews] = useState<Record<string, Preview | undefined>>({});
  const [toast, setToast] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now()); // ticks while a run is going, for the elapsed time

  const [savePanel, setSavePanel] = useState(false);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const shapeRef = useRef<HTMLElement>(null);
  const lastOpen = useRef<Open>(null);
  const drafted = useRef(false);

  // ---- boot: what the page needs, then which draft to open --------------------------------------------------------------------------
  const boot = useCallback(async () => {
    setFail(null);
    try {
      const [m, t, s] = await Promise.all([getOptionsMeta(), getTemplates(), getSaved()]);
      setMeta(m); setTemplates(t.templates); setLimits(t.limits);
      const q = new URLSearchParams(location.search);
      const id = q.get("id"), key = q.get("t");
      const periods = m.periods.map((p) => p.id);
      if (!periods.includes(DEFAULT_PERIOD) && periods[0]) setPeriod(periods[0]);
      const byId = id ? s.strategies.find((x) => x.id === id) : undefined;
      const tmpl = key ? t.templates.find((x) => x.id === key) : undefined;
      if (byId) { const draft = clone(byId.spec); setSpec(draft); setSaved({ id: byId.id, name: byId.name, hash: byId.spec_hash, base: draft }); setView("compose"); setKept(true); }
      else if (tmpl) { setSpec(clone(tmpl.spec)); setView("compose"); setKept(true); }
      else {
        const d = parseDraft(localStorage.getItem(DRAFT_KEY));
        if (d) {
          const was = d.savedId ? s.strategies.find((x) => x.id === d.savedId) : undefined; // deleted since? then it is an unsaved draft
          setSpec(d.spec); setSaved(was ? { id: was.id, name: was.name, hash: was.spec_hash, base: null } : null); setView("compose"); setKept(true);
          if (periods.includes(d.period)) setPeriod(d.period);
          if (d.custom && validDates(d.custom, t.limits.date_min, t.limits.date_max, t.limits.min_range_days)) setCustom(d.custom);
        }
      }
      setReady(true);
    } catch (e) { setFail(e instanceof ComposeError || e instanceof OptionsError ? (e.kind === "signin" ? "signin" : "offline") : "offline"); }
  }, []);
  useEffect(() => { void boot(); }, [boot]);

  // ---- the page's frame: body classes, the app bar's height for the sticky shape, the hairline once it sticks ---------------------------------
  useEffect(() => {
    document.body.dataset.view = "results";
    document.body.classList.add("opt-page", "compose-page");
    return () => document.body.classList.remove("compose-page");
  }, []);
  useEffect(() => { document.body.classList.toggle("start-view", view === "start"); }, [view]);
  useEffect(() => {
    const bar = document.querySelector<HTMLElement>(".appbar");
    const set = () => document.documentElement.style.setProperty("--cmp-bar-h", `${bar?.offsetHeight ?? 116}px`);
    const onScroll = () => {
      const el = shapeRef.current;
      el?.classList.toggle("stuck", innerWidth < 960 && el.getBoundingClientRect().top <= (bar?.offsetHeight ?? 116) + 1 && scrollY > 0);
    };
    set();
    addEventListener("resize", set); addEventListener("scroll", onScroll, { passive: true });
    return () => { removeEventListener("resize", set); removeEventListener("scroll", onScroll); };
  }, [ready]);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 1800); return () => clearTimeout(t); }, [toast]);

  // ---- the draft is kept in this browser, and the URL names a saved strategy ---------------------------------------------------------------
  useEffect(() => {
    if (!ready || !spec) return;
    drafted.current = true;
    try { localStorage.setItem(DRAFT_KEY, JSON.stringify({ spec, from: null, savedId: saved?.id ?? null, savedName: saved?.name ?? null, period, custom })); } catch { /* private mode */ }
  }, [ready, spec, saved, period, custom]);
  useEffect(() => {
    if (!ready) return;
    history.replaceState(history.state, "", saved ? `?id=${saved.id}` : location.pathname);
  }, [ready, saved]);

  // ---- the preview (the API's sentence, shape, legs, minimum and facts) ----------------------------------------------------------------------
  const pv = usePreview(view === "compose" ? spec : null);
  useEffect(() => { if (pv.error === "signin") setFail("signin"); }, [pv.error]);
  const current = pv.for === spec;
  const preview = pv.preview;
  const refused = current ? pv.refused : null;
  const facts = refused ? refused.facts : current && preview ? preview.facts : [];

  // the templates' previews: their thumbs, their sentence and shape on hover (desktop), their code line
  useEffect(() => {
    if (!templates.length) return;
    const ctl = new AbortController();
    templates.forEach((t) => previewSpec(t.spec, ctl.signal).then((r) => { if ("preview" in r && !ctl.signal.aborted) setTmplPreviews((p) => ({ ...p, [t.id]: r.preview })); }).catch(() => { /* the row has no thumb */ }));
    return () => ctl.abort();
  }, [templates]);
  useEffect(() => { if (templates.length && hover == null) setHover(templates[0].id); }, [templates, hover]);

  // ---- running --------------------------------------------------------------------------------------------------------------------------------
  const periodObj = meta?.periods.find((p) => p.id === period) ?? meta?.periods[0];
  const dates: Dates | null = custom ?? (periodObj ? { from: periodObj.from, to: periodObj.to } : null);
  const datesOk = !!limits && !!dates && (custom ? validDates(custom, limits.date_min, limits.date_max, limits.min_range_days) : true);
  const resultRef = useRef<HTMLDivElement>(null);
  const finished = useCallback((r: Finished) => {
    setResult(r);
    if (innerWidth < 960) requestAnimationFrame(() => document.getElementById("res")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }, []);
  const { run, start } = useRunner(finished, () => setFail("signin"));
  useEffect(() => {
    if (run.status !== "running") return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [run.status]);
  const runView: RunView = run.status === "running" ? { status: "running", elapsed: Math.max(0, Math.floor((now - run.since) / 1000)) } : run;
  const why = whyBlocked(facts) ?? (pv.error === "offline" ? ["Can't reach MICH"] : null);
  const blocked = !!facts.some((f) => f.blocking);
  const onRun = () => {
    if (!spec || !dates || blocked || !datesOk) return;
    setOpenRaw(null);
    void start(spec, dates.from, dates.to, custom ? null : period);
  };

  // ---- overlay -----------------------------------------------------------------------------------------------------------------------------------
  const builtinSpecs = useMemo(() => Object.fromEntries(templates.filter((t) => t.builtin).map((t) => [t.builtin as string, t.spec])), [templates]);
  const { overlay, failed: overlayFailed } = useOverlay(overlayKey, result, meta, builtinSpecs);
  useEffect(() => { if (overlayFailed) { setOverlayKey(""); setToast("Can't load that overlay"); } }, [overlayFailed]);
  useEffect(() => { if (overlayKey && meta && !meta.strategies.some((s) => s.key === overlayKey)) setOverlayKey(""); }, [overlayKey, meta]); // it was deleted
  const canOverlay = (key: string): boolean => {
    if (!result || !meta) return false;
    const s = meta.strategies.find((x) => x.key === key);
    if (!s) return false;
    if (result.periodId && hasResult(meta, key, result.periodId)) return true;
    return !!s.mine || !!builtinSpecs[key];
  };

  // ---- editing --------------------------------------------------------------------------------------------------------------------------------------
  const edit = useCallback((f: (s: Spec) => Spec) => { setSpec((s) => (s ? f(s) : s)); }, []);
  const setOpen = useCallback((o: Open) => {
    setOpenRaw((prev) => { if (o === null && prev) lastOpen.current = prev; return o; });
    if (o === null) requestAnimationFrame(() => { if (lastOpen.current) document.getElementById(`row-${lastOpen.current}`)?.focus(); });
  }, []);
  useEffect(() => {
    if (!open) return;
    requestAnimationFrame(() => {
      const ed = document.getElementById(`ed-${open}`);
      if (!ed) return;
      ed.querySelector<HTMLElement>(".handle, [role=radio][aria-checked=true], input")?.focus({ preventScroll: true });
      const r = ed.getBoundingClientRect();
      if (r.bottom > innerHeight - 16) scrollBy({ top: r.bottom - innerHeight + 24, behavior: "smooth" });
    });
  }, [open]);
  const dragStrike = useCallback((leg: number, pct: number) => edit((s) => setStrikePct(s, leg, pct)), [edit]);

  const pickTemplate = (t: Template) => {
    setSpec(clone(t.spec)); setSaved(null); setResult(null); setOverlayKey(""); setOpenRaw(null); setSavePanel(false); setConfirmDelete(false);
    setView("compose"); setKept(true);
    scrollTo(0, 0);
  };
  const startOver = () => { setView("start"); setOpenRaw(null); setSavePanel(false); setConfirmDelete(false); scrollTo(0, 0); };

  // ---- save and delete -----------------------------------------------------------------------------------------------------------------------------
  const title = saved ? saved.name : spec ? autoName(spec) : "";
  const fresh = current && !refused && !!preview; // the API has seen exactly this draft
  const dirty = !saved || !spec || !(spec === saved.base || (fresh && preview.spec_hash === saved.hash));
  const refreshMeta = () => { getOptionsMeta().then(setMeta).catch(() => { /* the overlay list stays as it was */ }); };
  const openSave = () => { setName(saved ? saved.name : title); setSaveError(""); setSavePanel(true); };
  const doSave = async () => {
    if (!spec || saving) return;
    const clean = name.trim();
    if (!clean) return;
    setSaving(true); setSaveError("");
    try {
      const r: Saved = await saveStrategy({ ...spec, name: clean }, clean, saved?.id);
      setSaved({ id: r.id, name: r.name, hash: r.spec_hash, base: spec });
      setSavePanel(false); setToast("Saved"); refreshMeta();
    } catch (e) {
      if (e instanceof ComposeError && e.kind === "signin") setFail("signin");
      else setSaveError(e instanceof ComposeError ? (e.kind === "offline" ? "Could not reach MICH" : e.message) : "Could not save");
    }
    setSaving(false);
  };
  const doDelete = async () => {
    if (!saved || deleting) return;
    setDeleting(true);
    try {
      await deleteStrategy(saved.id);
      setSaved(null); setConfirmDelete(false); setToast("Deleted"); refreshMeta();
    } catch (e) {
      if (e instanceof ComposeError && e.kind === "signin") setFail("signin");
      else { setConfirmDelete(false); setToast(e instanceof ComposeError && e.kind === "refused" ? e.message : "Could not delete"); }
    }
    setDeleting(false);
  };

  // ---- what the shape shows ------------------------------------------------------------------------------------------------------------------------
  const startPreview = view === "start" && hover ? tmplPreviews[hover] : undefined;
  const shown: Preview | null | undefined = view === "start" ? startPreview : preview;
  const curve = useMemo<number[] | null>(() => {
    if (view === "start") return startPreview ? startPreview.curve.map((c) => c.pnl) : null;
    if (!spec || !preview) return null;
    if (current && !refused) return preview.curve.map((c) => c.pnl); // the API's own
    return localCurve(spec, preview.legs) ?? preview.curve.map((c) => c.pnl); // before it answers (a drag) or when it refuses: from the last known premiums
  }, [view, startPreview, spec, preview, current, refused]);
  const kinks: Kink[] = useMemo(() => (view === "start" || !spec ? [] : spec.legs.map((l, i) => ({ leg: i, k: (isPct(l) ? l.strike.pct_of_spot : preview?.legs[i]?.strike_pct ?? 100) / 100, sell: l.side === "sell", draggable: isPct(l) })).filter((k) => !!preview)), [view, spec, preview]);
  const openLeg = open?.startsWith("leg:") ? Number(open.slice(4)) : null;
  const dte = view === "start" ? (hover && templates.find((t) => t.id === hover)?.spec.dte) || 30 : spec?.dte ?? 30;

  if (fail) return (
    <>
      <OptionsBar current="compose" theme={theme} flipTheme={flipTheme} />
      <div className="app"><section className="view results"><Panel kind={fail} onRetry={() => void boot()} /></section><SignOff /></div>
    </>
  );
  if (!ready || !meta || !limits || (view === "compose" && !spec)) return (
    <>
      <OptionsBar current="compose" theme={theme} flipTheme={flipTheme} />
      <div className="app"><section className="view results"><Loading /></section><SignOff /></div>
    </>
  );

  const start_ = view === "start";
  const headTitle = start_ ? "New strategy" : title;
  const running = run.status === "queued" || run.status === "running";
  const stale = !!result && !!spec && !!dates && (!sameSpec(result.spec, spec) || result.from !== dates.from || result.to !== dates.to);

  return (
    <>
      <OptionsBar current="compose" theme={theme} flipTheme={flipTheme} />
      <div className="app">
        <div className="cmp-work">
          <ComposeHead key={start_ ? "start" : "compose"} title={headTitle} code={shown?.code_line ?? ""} draft={!saved} start={start_}
            sentence={shown?.sentence ?? null} amount={shown?.min_capital.amount} spot={shown?.spot} stale={!start_ && !!refused} />
          <section className="cmp-shape cmp-col" id="shape" ref={shapeRef} aria-label="Payoff at expiry">
            <PayoffChart curve={curve} dte={dte} spot={shown?.spot ?? null} kinks={kinks} openLeg={openLeg} onDrag={dragStrike} label="Profit or loss at expiry against SPY's move" />
          </section>
          <aside className="view builder cmp-blocks" aria-label="Compose">
            <div className="cmp-blocks-in" onKeyDown={(e) => { if (e.key === "Escape" && open) { e.preventDefault(); setOpen(null); } }}>
              {start_ ? (
                <StartFrom templates={templates} previews={tmplPreviews} hover={hover} onHover={setHover} onPick={pickTemplate} canKeep={kept && !!spec} onKeep={() => setView("compose")} />
              ) : spec && (
                <>
                  <HoldingBlock spec={spec} open={open} setOpen={setOpen} edit={edit} />
                  <LegsBlock spec={spec} facts={facts} legs={preview?.legs ?? []} spot={preview?.spot ?? null} open={open} setOpen={setOpen} edit={edit} />
                  <ConditionsBlock spec={spec} facts={facts} open={open} setOpen={setOpen} edit={edit} />
                  <PeriodBlock periods={meta.periods} period={period} custom={custom} min={limits.date_min} max={limits.date_max} valid={datesOk}
                    onPeriod={(id) => { setPeriod(id); setCustom(null); }} onOpenCustom={() => periodObj && setCustom({ from: periodObj.from, to: periodObj.to })} onDates={setCustom} />
                  <div className="cmp-more">
                    <button type="button" className="text-btn" onClick={startOver}>Start over</button>
                    {saved && <button type="button" className="text-btn" onClick={() => setConfirmDelete(true)}>Delete</button>}
                  </div>
                  {confirmDelete && saved && (
                    <div className="confirm-panel" role="group" aria-label="Delete" onKeyDown={(e) => { if (e.key === "Escape" && !deleting) { e.preventDefault(); setConfirmDelete(false); } }}>
                      <div className="start-actions">
                        <button type="button" autoFocus className={`btn btn-primary${deleting ? " busy" : ""}`} disabled={deleting} aria-busy={deleting || undefined} onClick={() => void doDelete()}>
                          {deleting ? <><span className="spinner" aria-hidden="true" />Deleting&hellip;</> : `Delete ${saved.name}`}
                        </button>
                        {!deleting && <button type="button" className="text-btn" onClick={() => setConfirmDelete(false)}>Cancel</button>}
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
            {!start_ && spec && (
              <div className="actionbar cmp-actions">
                <ComposeActions runLabel={runLabel(period, custom)} run={runView} why={why} canRun={!blocked && datesOk} dirty={dirty} savePanel={savePanel} name={name} setName={setName}
                  saving={saving} saveError={saveError} onRun={onRun} onOpenSave={openSave} onSave={() => void doSave()} onCancelSave={() => setSavePanel(false)} />
              </div>
            )}
          </aside>
        </div>
        <div className="cmp-result-wrap cmp-col" ref={resultRef} aria-live="polite">
          {!start_ && result && (
            <ComposeResult result={result.data} meta={meta} stale={stale || running} running={running} overlay={overlay} overlayKey={overlayKey} canOverlay={canOverlay}
              onOverlay={setOverlayKey} onRunAgain={onRun} log={log} setLog={setLog} />
          )}
          {!start_ && !result && running && <ResultSkeleton />}
        </div>
        <SignOff />
      </div>
      {toast && <div className="toast show" role="status">{toast}</div>}
    </>
  );
}
