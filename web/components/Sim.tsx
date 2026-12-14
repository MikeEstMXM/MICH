"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { ApiFailure, Form, Holding, Meta, Period, RunResult, SecurityInfo } from "@/lib/types";
import { ApiException, getMeta, getRange, lookup, runBacktest } from "@/lib/api";
import { fd, num } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { holdingsFromParsed, parseParams, toParams } from "@/lib/url";
import { equalise, isEqualWeighted, totalWeight, weightsOff } from "@/lib/weights";
import { Builder } from "./Builder";
import { Icon } from "./Icon";
import { Results } from "./Results";
import { SearchSheet } from "./SearchSheet";
import { SignOff } from "./SignOff";

type Run = { status: "idle" } | { status: "loading"; sessions: number } | { status: "ok"; result: RunResult } | { status: "fail"; failure: ApiFailure };
const QUICK: Record<string, [string, number][]> = {
  big: [["AAPL", 20], ["MSFT", 20], ["NVDA", 20], ["AMZN", 20], ["GOOGL", 20]],
  qqq: [["QQQ", 100]],
  svb: [["AAPL", 25], ["MSFT", 25], ["NVDA", 25], ["SIVB", 25]],
};

const fromInfo = (s: SecurityInfo, weight = 0): Holding => ({
  id: s.id, symbol: s.symbol, name: s.name, weight, first_trade: s.first_trade, last_trade: s.last_trade, delisted: s.delisted,
  delist_date: s.delist_date, successor_symbol: s.successor_symbol, lives: s.lives,
  problem: s.bad_prices ? `${s.symbol} has unusable adjusted prices in the data and can't be simulated.` : undefined,
});

function Countdown({ seconds, onDone }: { seconds: number; onDone: () => void }) {
  const [left, setLeft] = useState(seconds);
  useEffect(() => { setLeft(seconds); }, [seconds]);
  useEffect(() => {
    if (left <= 0) { onDone(); return; }
    const t = setTimeout(() => setLeft((l) => l - 1), 1000);
    return () => clearTimeout(t);
  }, [left, onDone]);
  return <span className="countdown">{Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")}</span>;
}

export function Sim() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [metaFail, setMetaFail] = useState(false);
  const [form, setFormState] = useState<Form | null>(null);
  const [rev, setRev] = useState(0); // bumped when weights/amount are changed by the app, so inputs show the new values
  const [run, setRun] = useState<Run>({ status: "idle" });
  const [view, setView] = useState<"builder" | "results">("builder");
  const [search, setSearch] = useState<null | "holding" | "bench">(null);
  const [customOpen, setCustomOpen] = useState(false);
  const [banner, setBanner] = useState<{ title: string; body: string } | null>(null);
  const [log, setLog] = useState(false);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [toast, setToast] = useState<string | null>(null);
  const [rangeErr, setRangeErr] = useState<string | null>(null);
  const runUrl = useRef<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const metaRef = useRef<Meta | null>(null);

  const setForm = useCallback((f: Form) => setFormState(f), []);
  const bump = () => setRev((r) => r + 1);

  // ---- theme -----------------------------------------------------------------------------------------------------
  useEffect(() => { setTheme(document.documentElement.dataset.theme === "dark" ? "dark" : "light"); }, []);
  const flipTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("mich-theme", next); } catch { /* private mode */ }
    setTheme(next);
  };
  useEffect(() => { document.body.classList.toggle("search-open", search != null); }, [search]);
  useEffect(() => { document.body.dataset.view = view; }, [view]);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 2200); return () => clearTimeout(t); }, [toast]);

  // ---- running ---------------------------------------------------------------------------------------------------
  const execute = useCallback(async (f: Form, m: Meta) => {
    abort.current?.abort();
    const ctl = new AbortController();
    abort.current = ctl;
    setRun({ status: "loading", sessions: f.sessions });
    try {
      const result = await runBacktest(toParams(f, m), ctl.signal);
      if (!ctl.signal.aborted) setRun({ status: "ok", result });
    } catch (e) {
      if ((e as Error).name === "AbortError") return;
      setRun({ status: "fail", failure: e instanceof ApiException ? e.failure : { kind: "server" } });
    }
  }, []);

  const why = (f: Form | null): string | null => {
    if (!f) return null;
    if (!f.holdings.length) return "Add at least one stock to run.";
    if (f.holdings.some((h) => h.problem)) return "Fix or remove the symbol marked unknown to run.";
    if (f.holdings.some((h) => (h.last_trade && h.last_trade < f.from) || (h.first_trade && h.first_trade > f.to))) return "Remove the stock that doesn't trade in this period to run.";
    if (weightsOff(f.holdings)) return `Weights add up to ${Number(totalWeight(f.holdings).toFixed(2))}%. Make them 100% to run.`;
    if (f.sessions < 2) return "Pick a period of at least 2 trading sessions.";
    return null;
  };

  const startRun = () => {
    if (!form || !meta || why(form)) return;
    const url = "?" + toParams(form, meta, { run: true }).toString();
    runUrl.current = location.pathname + url;
    history.pushState({ view: "results", pushed: true }, "", url);
    setView("results");
    window.scrollTo(0, 0);
    void execute(form, meta);
  };

  // ---- loading the page (and shared links) -----------------------------------------------------------------------
  const boot = useCallback(async () => {
    setMetaFail(false);
    let m: Meta;
    try { m = await getMeta(); } catch { setMetaFail(true); return; }
    metaRef.current = m;
    setMeta(m);
    const parsed = parseParams(new URLSearchParams(location.search), m);
    const d = m.defaults;
    let from = parsed.from, to = parsed.to, period: Form["period"] = parsed.period ?? (parsed.from ? "Custom" : d.period), sessions = 0;
    try {
      const r = await getRange(from && to ? { from, to } : { p: parsed.period ?? d.period });
      from = r.from; to = r.to; sessions = r.sessions;
      if (!parsed.from && !parsed.period) period = d.period;
    } catch {
      const r = await getRange({ p: d.period }).catch(() => ({ from: m.first_session, to: m.last_session, sessions: m.sessions }));
      from = r.from; to = r.to; sessions = r.sessions; period = d.period;
    }
    let holdings = holdingsFromParsed(parsed.holdings);
    let bn: { title: string; body: string } | null = null;
    const benchId = parsed.bench ?? d.benchmark;
    let bench = { id: benchId, symbol: benchId.split("@")[0], name: null as string | null };
    try {
      const ids = [...new Set(holdings.map((h) => h.id))];
      if (ids.length) {
        const found = await lookup(ids);
        const unknown: string[] = [];
        holdings = holdings.map((h) => {
          const matches = found.results.find((r) => r.query === h.id)?.matches ?? [];
          let pick = matches.length === 1 ? matches[0] : undefined;
          if (matches.length > 1) { // bare ticker used by several companies: take the one trading in the period, if only one does
            const live = matches.filter((s) => s.first_trade <= to! && s.last_trade >= from!);
            pick = live.length === 1 ? live[0] : undefined;
            if (!pick) return { ...h, problem: `${h.symbol} was used by different companies. Remove it and search for the one you mean.` };
          }
          if (!pick) { unknown.push(h.symbol); return { ...h, problem: `No data for ${h.symbol}. Check the symbol or remove it.` }; }
          return { ...fromInfo(pick, h.weight) };
        });
        if (unknown.length || holdings.some((h) => h.problem)) {
          bn = { title: "This link has a symbol we can't use", body: `We loaded the rest of the portfolio. Fix or remove ${holdings.filter((h) => h.problem).map((h) => h.symbol).join(", ")} below to run it.` };
        }
      }
      const b = (await lookup([benchId])).results[0]?.matches ?? [];
      const live = b.filter((s) => s.first_trade <= from! && s.last_trade >= from!);
      const pb = b.length === 1 ? b[0] : live.length === 1 ? live[0] : undefined;
      if (pb) bench = { id: pb.id, symbol: pb.symbol, name: pb.name };
    } catch { /* offline: the rows stay without names; running will report the problem */ }
    const f: Form = {
      holdings, amount: parsed.amount && parsed.amount >= m.limits.min_amount && parsed.amount <= m.limits.max_amount ? parsed.amount : d.amount,
      period, from: from!, to: to!, sessions, strategy: m.strategies.some((s) => s.key === parsed.strategy) ? parsed.strategy! : d.strategy,
      sparams: parsed.sparams, bench, fee: parsed.fee ?? d.fee_bps, slip: parsed.slip ?? d.slippage_bps, fill: parsed.fill ?? d.fill,
    };
    setFormState(f);
    setCustomOpen(period === "Custom");
    setBanner(bn);
    bump();
    if (parsed.run && holdings.length && !holdings.some((h) => h.problem) && !weightsOff(holdings)) {
      runUrl.current = location.pathname + location.search;
      history.replaceState({ view: "results" }, "", location.search);
      setView("results");
      void execute(f, m);
    }
  }, [execute]);

  useEffect(() => { void boot(); }, [boot]);

  // keep the URL in step with the form (shareable builder state); a run URL is pushed separately on Run
  useEffect(() => {
    if (!form || !meta) return;
    const t = setTimeout(() => {
      if (view === "results" && new URLSearchParams(location.search).get("r") === "1") return;
      history.replaceState(history.state, "", "?" + toParams(form, meta).toString());
    }, 300);
    return () => clearTimeout(t);
  }, [form, meta, view]);

  useEffect(() => {
    const onPop = () => setView(new URLSearchParams(location.search).get("r") === "1" ? "results" : "builder");
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  // ---- edits -----------------------------------------------------------------------------------------------------
  const preset = async (p: Period) => {
    if (!form) return;
    setRangeErr(null);
    try {
      const r = await getRange({ p });
      setForm({ ...form, period: p, from: r.from, to: r.to, sessions: r.sessions });
    } catch { setRangeErr("Couldn't resolve that period. Check your connection."); }
  };
  const custom = async (from: string, to: string) => {
    if (!form) return;
    setFormState((f) => (f ? { ...f, period: "Custom", from, to } : f));
    try {
      const r = await getRange({ from, to });
      setRangeErr(null);
      setFormState((f) => (f ? { ...f, period: "Custom", from: r.from, to: r.to, sessions: r.sessions } : f));
    } catch (e) {
      setRangeErr(e instanceof ApiException && e.failure.kind === "invalid" ? e.failure.message : "Couldn't resolve those dates.");
      setFormState((f) => (f ? { ...f, sessions: 0 } : f));
    }
  };
  const pick = (s: SecurityInfo) => {
    if (!form) return;
    if (search === "bench") { setForm({ ...form, bench: { id: s.id, symbol: s.symbol, name: s.name } }); }
    else {
      const eq = isEqualWeighted(form.holdings);
      const hs = [...form.holdings, fromInfo(s, 0)];
      setForm({ ...form, holdings: eq ? equalise(hs) : hs });
      bump();
    }
    setSearch(null);
  };
  const quick = async (k: string) => {
    if (!form) return;
    const ids = QUICK[k];
    let hs: Holding[] = ids.map(([id, w]) => ({ id, symbol: id, name: null, weight: w }));
    try {
      const found = await lookup(ids.map(([id]) => id));
      hs = hs.map((h) => { const m = found.results.find((r) => r.query === h.id)?.matches[0]; return m ? fromInfo(m, h.weight) : h; });
    } catch { /* names will be missing; weights still fine */ }
    setForm({ ...form, holdings: hs });
    bump();
  };
  const share = async () => {
    if (!runUrl.current) return;
    const url = location.origin + runUrl.current;
    if (typeof navigator.share === "function" && matchMedia("(pointer: coarse)").matches) {
      try { await navigator.share({ title: "MICH Sim run", url }); } catch { /* cancelled */ }
    } else {
      try { await navigator.clipboard.writeText(url); setToast("Link copied. It opens this exact run."); } catch { setToast("Couldn't copy the link."); }
    }
  };
  const edit = () => {
    // Run pushed a history entry, so Back undoes it. A shared link that opened straight on results has nothing behind
    // it inside the app (back would leave the site): swap that entry for the builder instead.
    if (history.state?.pushed) history.back();
    else { if (form && meta) history.replaceState({ view: "builder" }, "", "?" + toParams(form, meta).toString()); setView("builder"); }
    window.scrollTo(0, 0);
  };

  // Phone tab "results": go forward to the run again (Edit went back one entry, or swapped the entry on a shared link).
  const showResults = () => {
    if (run.status === "idle" || !runUrl.current) return;
    history.pushState({ view: "results", pushed: true }, "", runUrl.current);
    setView("results");
    window.scrollTo(0, 0);
  };

  // ---- render ----------------------------------------------------------------------------------------------------
  const sessionsNote: React.ReactNode = form
    ? form.sessions >= 2 ? joinMeta([`${fd(form.from)} → ${fd(form.to)}`, `${num(form.sessions)} sessions`]) : rangeErr ?? "Pick a longer period"
    : "";

  return (
    <>
      <header className="appbar appbar--sticky">
        <a className="appbar-home" href="https://g1zoolu.com">
          <img src="/ds/dusk-logo.svg" alt="" width={24} height={24} />
          <span>home</span>
        </a>
        <a className="appbar-title" href="/">
          <span className="appbar-name">MICH</span>
          <i className="thread" aria-hidden="true" />
        </a>
        <div className="appbar-actions">
          <button className="appbar-icon share-btn" onClick={share} disabled={run.status !== "ok"} aria-label="Share this run"><Icon name="share-ios" size={24} /></button>
          <button className="appbar-icon" onClick={flipTheme} aria-label={theme === "dark" ? "Switch to Day" : "Switch to Dusk"}><Icon name={theme === "dark" ? "sun-light" : "half-moon"} size={24} /></button>
        </div>
        <nav className="appbar-tabs" aria-label="Views">
          <button type="button" aria-pressed={view === "builder"} onClick={() => { if (view !== "builder") edit(); }}>build</button>
          <button type="button" aria-pressed={view === "results"} disabled={run.status === "idle"} onClick={() => { if (view !== "results") showResults(); }}>results</button>
        </nav>
      </header>
      <div className="app">
        <main className="view builder" aria-label="Build a simulation">
          {metaFail && (
            <div className="state-panel err" role="alert"><Icon name="wifi-off" size={24} /><h2>Can&apos;t reach MICH Sim</h2>
              <p>Check your connection, then try again.</p><div className="actions"><button className="btn btn-secondary" onClick={() => void boot()}><Icon name="refresh-double" />Try again</button></div></div>
          )}
          {!meta && !metaFail && <div className="loading-line" style={{ marginTop: "var(--space-8)" }}><span className="loading-disc" aria-hidden="true" />Loading…</div>}
          {meta && form && (
            <Builder form={form} setForm={setForm} meta={meta} rev={rev} banner={banner} why={why(form)} running={run.status === "loading"}
              dataNote={`Daily Nasdaq prices from ${fd(meta.first_session)} to ${fd(meta.last_session)}, with delisted companies included.`}
              onRun={startRun} onOpenSearch={setSearch} onPreset={preset} onCustom={custom} customOpen={customOpen} setCustomOpen={setCustomOpen}
              sessionsNote={sessionsNote} onQuick={quick} />
          )}
        </main>
        <section className="view results" aria-label="Results" aria-live="polite">
          {run.status === "idle" && (
            <div className="sky-empty"><div className="glass"><h2>Results show up here</h2><p>Build a portfolio on the left, pick a period, and run it. You&apos;ll see how it grew, how far it fell, and which holdings did the work.</p></div></div>
          )}
          {run.status === "loading" && (
            <div aria-busy="true">
              <p className="loading-line"><span className="loading-disc" aria-hidden="true" />Simulating {num(run.sessions)} sessions…</p>
              <div className="skel" style={{ height: 20, width: "60%", marginTop: "var(--space-6)" }} />
              <div className="skel" style={{ height: 48, width: "45%", marginTop: "var(--space-2)" }} />
              <div className="skel" style={{ height: "var(--sim-chart-h)", marginTop: "var(--space-6)" }} />
              <div className="stats">{[0, 1, 2, 3].map((i) => <div className="stat" key={i}><div className="skel" style={{ height: 14, width: "60%" }} /><div className="skel" style={{ height: 26, width: "70%", marginTop: 8 }} /></div>)}</div>
            </div>
          )}
          {run.status === "ok" && <Results result={run.result} meta={meta} log={log} setLog={setLog} />}
          {run.status === "fail" && <FailPanel f={run.failure} onEdit={edit} onRetry={() => form && meta && void execute(form, meta)} />}
        </section>
        <SignOff />
      </div>
      {search && form && (
        <SearchSheet mode={search} have={new Set(form.holdings.map((h) => h.id))} full={form.holdings.length >= (meta?.limits.max_holdings ?? 50)} onPick={pick} onClose={() => setSearch(null)} />
      )}
      {toast && <div className="toast show" role="status">{toast}</div>}
    </>
  );
}

function FailPanel({ f, onEdit, onRetry }: { f: ApiFailure; onEdit: () => void; onRetry: () => void }) {
  const [ready, setReady] = useState(false);
  const done = useCallback(() => setReady(true), []);
  if (f.kind === "rate" || f.kind === "busy") {
    return (
      <div className="state-panel" role="alert"><Icon name="clock" size={24} />
        <h2>{f.kind === "rate" ? "Too many runs in a short time" : "The simulator is busy"}</h2>
        <p>{f.kind === "rate" ? "To keep MICH Sim quick for everyone, each connection gets a limited number of runs a minute. Your portfolio is saved in this page." : "Other runs are using it right now. Your portfolio is saved in this page."}</p>
        <div className="actions"><button className="btn btn-secondary" disabled={!ready} onClick={onRetry}>{ready ? "Try again" : <>Try again in <Countdown seconds={f.retryAfter} onDone={done} /></>}</button></div>
      </div>
    );
  }
  if (f.kind === "timeout") {
    return (
      <div className="state-panel err" role="alert"><Icon name="warning-triangle" size={24} /><h2>This run took too long</h2>
        <p>Runs stop after 10 seconds. Fewer holdings or a shorter period will finish faster.</p>
        <div className="actions"><button className="btn btn-secondary" onClick={onEdit}>Edit portfolio</button><button className="btn btn-secondary" onClick={onRetry}>Try again</button></div></div>
    );
  }
  if (f.kind === "offline") {
    return (
      <div className="state-panel err" role="alert"><Icon name="wifi-off" size={24} /><h2>Can&apos;t reach MICH Sim</h2>
        <p>Check your connection, then try again. Nothing you entered has been lost.</p>
        <div className="actions"><button className="btn btn-secondary" onClick={onRetry}><Icon name="refresh-double" />Try again</button></div></div>
    );
  }
  if (f.kind === "invalid") {
    return (
      <div className="state-panel err" role="alert"><Icon name="warning-triangle" size={24} /><h2>This run can&apos;t be made</h2>
        <p>{f.message}</p>
        <div className="actions"><button className="btn btn-secondary" onClick={onEdit}>Edit portfolio</button></div></div>
    );
  }
  return (
    <div className="state-panel err" role="alert"><Icon name="warning-triangle" size={24} /><h2>Something went wrong on our side</h2>
      <p>Try again in a moment.</p>
      <div className="actions"><button className="btn btn-secondary" onClick={onRetry}><Icon name="refresh-double" />Try again</button></div></div>
  );
}
