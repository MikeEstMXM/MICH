"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FuturesError, getBoard, getCloses, HEADING, layout, day, type Board, type Closes, type Detail, type Front } from "@/lib/futures";
import { initialLengths, lengthMax, STORAGE_KEY, formatLengths, DEFAULT_LENGTHS, tally, trendOf, type Lengths, type TrendRead } from "@/lib/futures-trend";
import { joinMeta } from "@/lib/meta";
import { useTheme } from "@/lib/useTheme";
import { Icon } from "../Icon";
import { OptionsBar } from "../OptionsBar";
import { Loading, Panel, type Failure } from "../OptionsPanels";
import { SignOff } from "../SignOff";
import { FindSheet } from "./FindSheet";
import { Lengths as LengthsControl } from "./Lengths";
import { Group, type ListContext } from "./Rows";
import { MarketScreen, type ScreenContext, type Series, type View } from "./MarketScreen";

const REFRESH_MS = 30 * 60_000; // the prices change once a night (and hourly after); a page left open asks again when it comes back to the front after this long
/** What an opened market's history entry carries (an entry this page pushed, so "All markets" goes back instead of adding another entry,
 *  also after the browser's own back and forward). */
const OPENED = { futuresOpen: true };
const isOpened = (state: unknown) => typeof state === "object" && state !== null && (state as typeof OPENED).futuresOpen === true;
const PATH: Record<View, string> = { prices: "/options/futures", trend: "/options/futures/trend" };

/** Desktop (960 px and up): the list is the left column and the open market the right one; below it they are two screens. */
function useDesktop() {
  const [yes, setYes] = useState(false);
  useEffect(() => {
    const mq = matchMedia("(min-width: 960px)");
    const update = () => setYes(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  return yes;
}

const hashSymbol = () => { let h = location.hash.slice(1); try { h = decodeURIComponent(h); } catch { /* a malformed hash is used as it is */ } return h; };

/** The Prices | Trend switch: two links (they work without script), each carrying the open market in its hash. */
function Switch({ view, hash, small, onSwitch }: { view: View; hash: string; small?: boolean; onSwitch: (v: View) => void }) {
  return (
    <nav className={`seg sans fut-views${small ? " small" : ""}`} aria-label="Views">
      {(["prices", "trend"] as const).map((v) => (
        <a key={v} href={PATH[v] + hash} aria-current={view === v ? "page" : undefined} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return; e.preventDefault(); onSwitch(v); }}>
          {v === "prices" ? "Prices" : "Trend"}
        </a>
      ))}
    </nav>
  );
}

/** /options/futures (Prices) and /options/futures/trend (Trend): one page, two views of the same markets. The list is the board; an open market fetches its own
 *  document; the Trend view loads the closes once and computes every average here, so a length changes every row at once with no request.
 *  Same Access gating as /options. Spec: design-v2/spec.md. */
export function FuturesPage({ view: first }: { view: View }) {
  const [view, setView] = useState<View>(first);
  const [board, setBoard] = useState<Board | null>(null);
  const [closes, setCloses] = useState<Closes | null>(null);
  const [fail, setFail] = useState<Failure | "nodata" | null>(null);
  const [closesFail, setClosesFail] = useState<Failure | "nodata" | null>(null);
  const [theme, flipTheme] = useTheme();
  const [openSym, setOpenSym] = useState<string | null>(null);
  const [more, setMore] = useState<ReadonlySet<string>>(new Set());
  const [finding, setFinding] = useState(false);
  const [lengths, setLengths] = useState<Lengths>(DEFAULT_LENGTHS);
  const desktop = useDesktop();
  const opener = useRef<HTMLElement | null>(null);
  const loadedAt = useRef(0);
  const seq = useRef(0);
  const listY = useRef(0);          // the list's scroll position while a market is open on a phone
  const viewNow = useRef<View>(first);            // the view shown, for the history listeners
  const shownNow = useRef<string | null>(null);   // the market open right now, as the history listeners see it
  const details = useRef(new Map<string, Detail>()), fronts = useRef(new Map<string, Front>());

  const load = useCallback(async (isFirst = false) => {
    const mine = ++seq.current;
    try {
      const d = await getBoard();
      if (mine !== seq.current) return;
      loadedAt.current = Date.now();
      setBoard((old) => {
        if (old && old.version !== d.version) { details.current.clear(); fronts.current.clear(); }
        return d;
      });
      setFail(null);
    } catch (e) {
      if (mine !== seq.current || (e as Error).name === "AbortError") return;
      const kind = e instanceof FuturesError ? e.kind : "offline";
      if (kind === "signin" || kind === "nodata") setFail(kind);
      else if (isFirst) setFail("offline");   // a later refresh that fails leaves what is on screen
    }
  }, []);
  useEffect(() => { void load(true); }, [load]);
  useEffect(() => {
    const back = () => { if (document.visibilityState === "visible" && Date.now() - loadedAt.current > REFRESH_MS) { void load(); setCloses(null); } };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, [load]);
  useEffect(() => {
    document.body.classList.add("opt-page", "fut-page");
    return () => { document.body.classList.remove("opt-page", "fut-page"); delete document.body.dataset.view; };
  }, []);

  // the closes behind Trend: loaded once, when Trend is first shown (and again after a long absence)
  const closesTry = useRef(0);
  const [closesRetry, setClosesRetry] = useState(0);
  useEffect(() => {
    if (view !== "trend" || !board || closes || closesFail) return;
    const ctl = new AbortController();
    const mine = ++closesTry.current;
    getCloses(ctl.signal).then((c) => { if (mine === closesTry.current) setCloses(c); }, (e) => {
      if (ctl.signal.aborted || (e as Error).name === "AbortError" || mine !== closesTry.current) return;
      setClosesFail(e instanceof FuturesError && (e.kind === "signin" || e.kind === "nodata") ? e.kind : "offline");
    });
    return () => ctl.abort();
  }, [view, board, closes, closesFail, closesRetry]);

  const lay = useMemo(() => (board ? layout(board) : null), [board]);
  const series = useMemo(() => new Map<string, Series>((closes?.markets ?? []).map((m) => [m.symbol, m])), [closes]);
  const max = useMemo(() => lengthMax(board ? board.markets.map((m) => series.get(m.symbol)?.close.length ?? 0) : []), [board, series]);
  useEffect(() => {          // the remembered lengths, once the closes say how long an average can be
    if (!closes) return;
    setLengths(initialLengths((k) => localStorage.getItem(k), max));
  }, [closes, max]);
  const onLengths = useCallback((next: (cur: Lengths) => Lengths) => {
    setLengths((cur) => {
      const n = next(cur);
      if (n.s === cur.s && n.l === cur.l) return cur;
      try { localStorage.setItem(STORAGE_KEY, formatLengths(n)); } catch { /* private mode: not remembered */ }
      return n;
    });
  }, []);
  const reads = useMemo(() => {
    const out = new Map<string, TrendRead>();
    if (board) for (const m of board.markets) out.set(m.symbol, trendOf(series.get(m.symbol)?.close, lengths));
    return out;
  }, [board, series, lengths]);
  const mainTally = useMemo(() => tally(lay ? lay.mains.map((m) => reads.get(m.symbol)?.state ?? null) : []), [lay, reads]);

  // ---- the open market: the hash is the state ----
  const known = useCallback((s: string | null) => (s && lay?.by.has(s) ? s : null), [lay]);
  const open = useCallback((symbol: string) => {
    if (!lay || !lay.by.has(symbol)) return;
    const g = lay.by.get(lay.home(symbol))!.group;
    if (!lay.groups.find((x) => x.name === g)?.head.some((m) => m.symbol === lay.home(symbol))) setMore((s) => new Set(s).add(g));   // its row sits in its group's "more"
    const isOpen = document.body.dataset.view === "results";
    if (!desktop && !isOpen) listY.current = window.scrollY;
    const url = location.pathname + location.search + "#" + symbol;
    if (!desktop && !isOpen && location.hash.slice(1) !== symbol) history.pushState(OPENED, "", url);     // the entry carries a marker: back, forward and back again still know it is ours
    else if (location.hash.slice(1) !== symbol) history.replaceState(history.state, "", url);
    shownNow.current = symbol;
    setOpenSym(symbol);
    window.scrollTo(0, 0);
  }, [lay, desktop]);
  const back = useCallback(() => {
    if (isOpened(history.state)) { history.back(); return; }          // the popstate below closes it
    history.replaceState(history.state, "", location.pathname + location.search);
    shownNow.current = null;
    setOpenSym(null);
  }, []);
  useEffect(() => {          // a link to /options/futures#ES, and the browser's own back and forward
    if (!lay) return;
    const fromHash = () => {
      const s = known(hashSymbol());
      shownNow.current = s;
      setOpenSym(s);
      // going back lands on the entry the market was opened from, which may carry the other view's address: the address follows the view shown
      if (location.pathname !== PATH[viewNow.current]) history.replaceState(history.state, "", PATH[viewNow.current] + location.search + location.hash);
    };
    fromHash();
    window.addEventListener("popstate", fromHash);
    window.addEventListener("hashchange", fromHash);    // both can fire for one move; the second finds nothing changed
    return () => { window.removeEventListener("popstate", fromHash); window.removeEventListener("hashchange", fromHash); };
  }, [lay, known]);
  useEffect(() => {          // the phone shows the list or the market; coming back puts the list where it was
    const was = document.body.dataset.view;
    document.body.dataset.view = openSym ? "results" : "builder";
    if (was === "results" && !openSym && !desktop) requestAnimationFrame(() => window.scrollTo(0, listY.current));
  }, [openSym, desktop]);

  const shown = openSym ?? (desktop && board ? board.headline[0]?.symbol ?? board.markets[0]?.symbol ?? null : null);
  const hash = openSym ? `#${openSym}` : "";
  const onSwitch = useCallback((v: View) => {
    viewNow.current = v;
    setView(v);
    history.replaceState(history.state, "", PATH[v] + location.hash);
  }, []);

  // search: on desktop the sheet is a popover under the field that opened it
  const openFind = useCallback(() => {
    const trig = Array.from(document.querySelectorAll<HTMLElement>("[data-find]")).find((b) => b.offsetParent) ?? null;   // the one in view
    opener.current = trig;   // focus goes back to it, also on a phone where a tap does not focus the button
    if (trig) document.body.style.setProperty("--pop-top", trig.getBoundingClientRect().top + "px");
    setFinding(true);
  }, []);
  const closeFind = useCallback(() => { setFinding(false); opener.current?.focus(); }, []);
  const pick = useCallback((symbol: string) => {
    setFinding(false);
    open(symbol);
    if (desktop) requestAnimationFrame(() => document.querySelector(`.fut-list [data-sym="${lay?.home(symbol) ?? symbol}"]`)?.scrollIntoView({ block: "nearest" }));
  }, [open, desktop, lay]);
  useEffect(() => {   // "/" opens the search on desktop
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || finding || e.metaKey || e.ctrlKey || e.altKey || (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
      e.preventDefault(); openFind();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [finding, openFind]);

  const onMore = useCallback((group: string, isOpen: boolean) => {
    setMore((s) => { if (s.has(group) === isOpen) return s; const n = new Set(s); if (isOpen) n.add(group); else n.delete(group); return n; });
  }, []);

  const trendReady = view !== "trend" || !!closes;
  const retryBoard = () => { setFail(null); void load(true); };
  const retryCloses = () => { setClosesFail(null); setClosesRetry((n) => n + 1); };
  const switcher = <Switch view={view} hash={hash} onSwitch={onSwitch} />;

  const market = shown && board && lay ? board.markets.find((m) => m.symbol === shown) : null;
  const screen: ScreenContext | null = board && lay ? {
    board, lay, view, switcher: <Switch view={view} hash={hash} small onSwitch={onSwitch} />, onBack: back, onOpen: open,
    details: details.current, fronts: fronts.current, series, reads, lengths, max, tally: mainTally, onLengths,
  } : null;
  const listCtx: ListContext | null = board && lay ? {
    view, asOf: board.as_of, lay, lengths, reads, moreOpen: more, currentRow: shown ? lay.home(shown) : null, onMore, onOpen: open,
  } : null;

  const title = HEADING;
  const meta = board ? (view === "trend"
    ? (closes ? `Closes ${day(closes.as_of, true)}` : "")
    : joinMeta([`Prices ${day(board.as_of, true)}`, board.positioning_as_of ? `Funds ${day(board.positioning_as_of)}` : ""]))
    : "";
  const trendFail = view === "trend" && closesFail;
  return (
    <>
      <OptionsBar current="futures" theme={theme} flipTheme={flipTheme} />
      <div className={`app${fail || (!board && !fail) || trendFail ? " fut-state" : ""}`}>
        <aside className="view builder fut-list" aria-label="Markets">
          {fail === "nodata" && <header className="fut-head"><h1>{title}</h1></header>}
          {fail === "nodata" && <div className="state-panel"><h2>No data yet</h2></div>}
          {(fail === "signin" || fail === "offline") && <Panel kind={fail} onRetry={retryBoard} />}
          {!fail && !board && <header className="fut-head"><h1>{title}</h1>{switcher}</header>}
          {!fail && !board && <Loading />}
          {board && lay && listCtx && !fail && (
            <>
              <header className="fut-head">
                {meta && <p className="meta">{meta}</p>}
                <h1>{title}</h1>
                {switcher}
                {view === "trend" && closes && <LengthsControl lengths={lengths} max={max} tally={mainTally} onChange={onLengths} />}
                {!trendFail && (
                  <div className="fut-find">
                    <button className="input search-trigger" type="button" data-find onClick={openFind}><Icon name="search" /><span>Name, code or ETF</span></button>
                  </div>
                )}
              </header>
              {trendFail === "nodata" && <div className="state-panel"><h2>No data yet</h2></div>}
              {(trendFail === "signin" || trendFail === "offline") && <Panel kind={trendFail} onRetry={retryCloses} />}
              {!trendFail && !trendReady && <Loading />}
              {!trendFail && trendReady && lay.groups.map((g) => <Group key={g.name} g={g} ctx={listCtx} />)}
            </>
          )}
        </aside>
        <main className="view results fut-market" id="market" aria-label="Market">
          {board && lay && !fail && screen && market && !trendFail && trendReady && <MarketScreen key={`${market.symbol}-${view}`} m={market} ctx={screen} />}
        </main>
        <SignOff />
      </div>
      {finding && board && lay && <FindSheet board={board} lay={lay} view={view} reads={reads} onPick={pick} onClose={closeFind} />}
    </>
  );
}
