"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { OptionsMeta } from "@/lib/options";
import { getOptionsMeta, OptionsError } from "@/lib/options";
import type { PaperState } from "@/lib/paper";
import { anchors, getPaperState, liveBooks, reinitPaper } from "@/lib/paper";
import { usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";
import { useTheme } from "@/lib/useTheme";
import { ConfirmPanel } from "./ConfirmPanel";
import { Icon } from "./Icon";
import { OptionsBar } from "./OptionsBar";
import { Loading, Panel, type Failure } from "./OptionsPanels";
import { PaperAccountList } from "./PaperAccountList";
import { PaperStatus } from "./PaperStatus";
import { PaperStrategy } from "./PaperStrategy";
import { SignOff } from "./SignOff";

const POLL_MS = 30_000;

/** /options/paper: the account (running strategies and unallocated cash) and each running strategy as a small result.
 *  Same Access gating as /options: a lapsed session shows the Signed out panel. Spec: design/paper/spec.md section 3. */
export function PaperPage() {
  const [state, setState] = useState<PaperState | null>(null);
  const [meta, setMeta] = useState<OptionsMeta | null>(null);
  const [fail, setFail] = useState<Failure | null>(null);
  const [theme, flipTheme] = useTheme();
  const [reinit, setReinit] = useState<"closed" | "confirm" | "busy" | "sent">("closed");
  const [reinitErr, setReinitErr] = useState("");
  const [toast, setToast] = useState<string | null>(null);
  const reinitBtn = useRef<HTMLButtonElement>(null);
  const wasConfirm = useRef(false);
  const scrolled = useRef(false);
  const metaTried = useRef(false);

  const seq = useRef(0); // a slow, older answer never overwrites a newer one
  const load = useCallback(async (first = false) => {
    const mine = ++seq.current;
    try {
      const s = await getPaperState();
      if (mine !== seq.current) return;
      setState(s); setFail(null);
    } catch (e) {
      if (mine !== seq.current) return;
      const kind = e instanceof OptionsError ? e.kind : "offline";
      if (kind === "signin") setFail("signin");
      else if (first) setFail("offline"); // a later poll that fails leaves what is on screen
      return;
    }
    if (!metaTried.current) { // the strategies' setting labels; the page works without them
      metaTried.current = true;
      try { setMeta(await getOptionsMeta()); } catch (e) { if (e instanceof OptionsError && e.kind === "signin") setFail("signin"); }
    }
  }, []);
  useEffect(() => { void load(true); }, [load]);
  useEffect(() => {
    const tick = () => { if (document.visibilityState === "visible") void load(); };
    const t = setInterval(tick, POLL_MS);
    document.addEventListener("visibilitychange", tick);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", tick); };
  }, [load]);
  useEffect(() => {
    document.body.dataset.view = "results";
    document.body.classList.add("opt-page");
    return () => document.body.classList.remove("opt-page");
  }, []);
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(null), 2200); return () => clearTimeout(t); }, [toast]);
  useEffect(() => { if (reinit === "closed" && wasConfirm.current) reinitBtn.current?.focus(); wasConfirm.current = reinit !== "closed"; }, [reinit]);

  const live = state ? liveBooks(state) : [];
  const ids = anchors(live);
  // a link to /options/paper#CODE: the page arrives before the strategies do, so the jump waits for them
  useEffect(() => {
    if (scrolled.current || !live.length || !location.hash) return;
    scrolled.current = true;
    let id = location.hash.slice(1);
    try { id = decodeURIComponent(id); } catch { /* a malformed hash is used as it is */ }
    document.getElementById(id)?.scrollIntoView();
  }, [live.length]);

  const refreshSoon = () => { void load(); setTimeout(() => void load(), 3000); setTimeout(() => void load(), 10000); };
  const needsReinit = !!state?.status.needs_reinit;

  const doReinit = async () => {
    setReinit("busy"); setReinitErr("");
    const r = await reinitPaper();
    if (r.ok) { setReinit("sent"); setToast("Re-initialised"); refreshSoon(); return; }
    setReinit("confirm");
    if (r.kind === "signin") setFail("signin"); else setReinitErr(r.message);
  };

  const status = state ? <PaperStatus state={state} /> : null;
  return (
    <>
      <OptionsBar current="paper" theme={theme} flipTheme={flipTheme} />
      <div className="app">
        {state && !fail && (
          <aside className="view builder picker paper-side" aria-label="Paper account">
            {!needsReinit && <>{status}<PaperAccountList books={live} ids={ids} unallocated={state.unallocated} /></>}
          </aside>
        )}
        <section className={`view results${needsReinit && !fail ? " reinit-page" : ""}`} aria-label="Paper trading" aria-live="polite">
          {fail && <Panel kind={fail} onRetry={() => { setFail(null); void load(true); }} />}
          {!fail && !state && <Loading />}
          {!fail && state && needsReinit && (
            <>
              {status}
              {reinit === "sent" ? (
                <p className="start-fact"><span>{"Re-initialising\u2026"}</span></p>
              ) : reinit === "closed" ? (
                <div className="reinit"><button ref={reinitBtn} className="btn btn-secondary" onClick={() => { setReinitErr(""); setReinit("confirm"); }}>Re-initialise</button></div>
              ) : (
                <ConfirmPanel className="reinit" label="Re-initialise" confirm="Re-initialise" busyLabel={"Re-initialising\u2026"} busy={reinit === "busy"} error={reinitErr}
                  what={joinMeta([`Archives ${state.status.archives_books ?? 0} ${state.status.archives_books === 1 ? "book" : "books"}`, `${usd(state.status.new_account?.cash ?? 0)} unallocated`])}
                  onConfirm={() => void doReinit()} onCancel={() => setReinit("closed")} />
              )}
            </>
          )}
          {!fail && state && !needsReinit && (
            <>
              {status}
              {live.length > 0 ? (
                <>
                  <PaperAccountList books={live} ids={ids} unallocated={state.unallocated} />
                  {live.map((b) => (
                    <PaperStrategy key={b.id} book={b} id={ids.get(b.id) ?? b.code} dup={live.filter((x) => x.code === b.code).length > 1} params={meta?.strategies.find((x) => x.key === b.code)?.params}
                      onStopped={() => { setToast("Stopped"); refreshSoon(); }} onSignedOut={() => setFail("signin")} />
                  ))}
                </>
              ) : (
                <div className="paper-empty">
                  <h2>Nothing running</h2>
                  <PaperAccountList books={[]} ids={ids} unallocated={state.unallocated} />
                  <a className="text-btn" href="/options">Open backtest <Icon name="nav-arrow-right" /></a>
                </div>
              )}
            </>
          )}
        </section>
        <SignOff />
      </div>
      {toast && <div className="toast show" role="status">{toast}</div>}
    </>
  );
}
