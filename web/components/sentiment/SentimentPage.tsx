"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Sentiment } from "@/lib/sentiment";
import { getSentiment, layout, SentimentError } from "@/lib/sentiment";
import { useTheme } from "@/lib/useTheme";
import { OptionsBar } from "../OptionsBar";
import { Loading, Panel, type Failure } from "../OptionsPanels";
import { SignOff } from "../SignOff";
import { FindSheet } from "./FindSheet";
import { MarketGroup } from "./MarketGroup";
import { Summary } from "./Summary";

const REFRESH_MS = 30 * 60_000; // the data changes once a day; a page left open asks again when it comes back to the front after this long

/** /options/sentiment: which way money is leaning (the reading and what drives it), then every futures market in its group, opened in place.
 *  Same Access gating as /options. Spec: design/sentiment/spec.md. */
export function SentimentPage() {
  const [doc, setDoc] = useState<Sentiment | null>(null);
  const [fail, setFail] = useState<Failure | "nodata" | null>(null);
  const [theme, flipTheme] = useTheme();
  const [openSym, setOpenSym] = useState<string | null>(null);
  const [hit, setHit] = useState<string | null>(null);
  const [more, setMore] = useState<ReadonlySet<string>>(new Set());
  const [finding, setFinding] = useState(false);
  const opener = useRef<HTMLElement | null>(null);
  const scrollTo = useRef<{ id: string; focus?: string } | null>(null);   // an element to bring into view once it is on the page (and the row to focus, after a search pick)
  const loadedAt = useRef(0);
  const seq = useRef(0);

  const load = useCallback(async (first = false) => {
    const mine = ++seq.current;
    try {
      const d = await getSentiment();
      if (mine !== seq.current) return;
      loadedAt.current = Date.now();
      setDoc(d); setFail(null);
    } catch (e) {
      if (mine !== seq.current || (e as Error).name === "AbortError") return;
      const kind = e instanceof SentimentError ? e.kind : "offline";
      if (kind === "signin" || kind === "nodata") setFail(kind);
      else if (first) setFail("offline");   // a later refresh that fails leaves what is on screen
    }
  }, []);
  useEffect(() => { void load(true); }, [load]);
  useEffect(() => {
    const back = () => { if (document.visibilityState === "visible" && Date.now() - loadedAt.current > REFRESH_MS) void load(); };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, [load]);
  useEffect(() => {
    document.body.dataset.view = "results";
    document.body.classList.add("opt-page", "sent-page");
    return () => document.body.classList.remove("opt-page", "sent-page");
  }, []);

  const lay = useMemo(() => (doc ? layout(doc) : null), [doc]);

  /** Open a market (a smaller listing opens its main market and is marked in "Also listed"). Tapping the open one closes it. */
  const openMarket = useCallback((symbol: string, how: { force?: boolean; scroll?: boolean; focus?: boolean } = {}) => {
    if (!lay || !lay.by.has(symbol)) return;
    const target = lay.home(symbol), kid = target !== symbol;
    if (openSym === target && !how.force) { setOpenSym(null); setHit(null); history.replaceState(null, "", location.pathname + location.search); return; }
    const g = lay.by.get(target)!.group;
    const inHead = lay.groups.find((x) => x.name === g)?.head.some((m) => m.symbol === target);
    if (!inHead) setMore((s) => new Set(s).add(g));   // the market sits in its group's "more": open that first
    setOpenSym(target); setHit(kid ? symbol : null);
    history.replaceState(null, "", `${location.pathname}${location.search}#${target}`);
    if (how.scroll) scrollTo.current = { id: kid ? `k-${symbol}` : `m-${target}`, focus: how.focus ? `m-${target}` : undefined };
  }, [lay, openSym]);

  // a market that is not on the page any more (a refresh dropped it) is not open either
  useEffect(() => { if (lay && openSym && !lay.by.has(openSym)) { setOpenSym(null); setHit(null); } }, [lay, openSym]);

  // a link to /options/sentiment#ES opens that market once the data is here
  const hashed = useRef(false);
  useEffect(() => {
    if (!lay || hashed.current) return;
    hashed.current = true;
    let h = location.hash.slice(1);
    try { h = decodeURIComponent(h); } catch { /* a malformed hash is used as it is */ }
    if (h) openMarket(h, { force: true, scroll: true });
  }, [lay, openMarket]);
  // a hash typed or pasted while the page is open
  useEffect(() => {
    const onHash = () => {
      let h = location.hash.slice(1);
      try { h = decodeURIComponent(h); } catch { /* a malformed hash is used as it is */ }
      if (h) openMarket(h, { force: true, scroll: true });
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [openMarket]);
  useEffect(() => {
    const todo = scrollTo.current;
    if (!todo) return;
    const el = document.getElementById(todo.id);
    if (!el) return;
    scrollTo.current = null;
    el.scrollIntoView({ block: kidBlock(todo.id) });
    if (todo.focus) document.getElementById(todo.focus)?.focus({ preventScroll: true });   // the keyboard picks up where the search left off
  });

  // search: on desktop the sheet is a popover under the field that opened it
  const openFind = useCallback(() => {
    const trig = Array.from(document.querySelectorAll<HTMLElement>("[data-find]")).find((b) => b.offsetParent) ?? null;   // the one in view (the other copy is hidden)
    opener.current = trig;   // focus goes back to it, also on a phone where a tap does not focus the button
    if (trig) document.body.style.setProperty("--pop-top", trig.getBoundingClientRect().top + "px");
    setFinding(true);
  }, []);
  const closeFind = useCallback(() => { setFinding(false); opener.current?.focus(); }, []);
  const pick = useCallback((symbol: string) => { setFinding(false); openMarket(symbol, { force: true, scroll: true, focus: true }); }, [openMarket]);
  useEffect(() => {   // "/" opens the search on desktop
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || finding || e.metaKey || e.ctrlKey || e.altKey || (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
      e.preventDefault(); openFind();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [finding, openFind]);

  const onMore = useCallback((group: string, open: boolean) => {
    setMore((s) => { if (s.has(group) === open) return s; const n = new Set(s); if (open) n.add(group); else n.delete(group); return n; });
    if (!open && lay && openSym) {   // closing "more" takes an open market inside it with it
      const m = lay.by.get(openSym);
      if (m && m.group === group && !lay.groups.find((g) => g.name === group)?.head.some((h) => h.symbol === openSym)) {
        setOpenSym(null); setHit(null); history.replaceState(null, "", location.pathname + location.search);
      }
    }
  }, [lay, openSym]);
  const go = useCallback((symbol: string) => openMarket(symbol, { force: true, scroll: true }), [openMarket]);

  const ctx = doc && lay ? { asOf: doc.as_of, fundsAsOf: doc.positioning_as_of, lay, openSym, hit, moreOpen: more, onMore, onRow: (s: string) => openMarket(s) } : null;
  return (
    <>
      <OptionsBar current="sentiment" theme={theme} flipTheme={flipTheme} />
      <div className="app">
        {doc && !fail && <aside className="view builder sent-side" aria-label="Summary"><Summary doc={doc} onGo={go} onFind={openFind} /></aside>}
        <main className="view results sent-main" aria-label="Futures sentiment">
          {fail === "nodata" && <div className="state-panel"><h2>No data yet</h2></div>}
          {(fail === "signin" || fail === "offline") && <Panel kind={fail} onRetry={() => { setFail(null); void load(true); }} />}
          {!fail && !doc && <Loading />}
          {doc && !fail && ctx && lay && (
            <>
              <Summary doc={doc} onGo={go} onFind={openFind} />
              {lay.groups.map((g) => <MarketGroup key={g.name} g={g} ctx={ctx} />)}
            </>
          )}
        </main>
        <SignOff />
      </div>
      {finding && doc && lay && <FindSheet doc={doc} lay={lay} onPick={pick} onClose={closeFind} />}
    </>
  );
}

/** A smaller listing in "Also listed" is brought to the middle (its main market's row is above it); everything else goes to the top. */
const kidBlock = (id: string): ScrollLogicalPosition => (id.startsWith("k-") ? "center" : "start");
