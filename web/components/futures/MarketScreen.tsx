"use client";
import { useEffect, useMemo, useState } from "react";
import {
  codeLine, day, dayIn, dir, EXPIRIES_FIRST, expiryRows, funds, getDetail, getFront, in32, month, ordinal, pct, points, price, signed, strip, who,
  FuturesError, type Board, type Detail, type Front, type Layout, type Market,
} from "@/lib/futures";
import { sma, type Lengths, type Tally, type TrendRead } from "@/lib/futures-trend";
import { joinMeta } from "@/lib/meta";
import { Icon } from "../Icon";
import { Loading, Panel, type Failure } from "../OptionsPanels";
import { CurveChart, LineChart, Readout } from "./Charts";
import { Lengths as LengthsControl } from "./Lengths";
import { emptyRead, PriceRow, TrendCols, TrendMark, TrendRow } from "./Rows";

export type View = "prices" | "trend";
export interface Series { dates: string[]; close: number[] }

export interface ScreenContext {
  board: Board; lay: Layout; view: View;
  /** the Prices | Trend switch (small, for the phone's market bar) */
  switcher: React.ReactNode;
  onBack: () => void; onOpen: (symbol: string) => void;
  /** loaded documents are kept for the page's life, so going back to a market (or to Front month) asks for nothing again */
  details: Map<string, Detail>; fronts: Map<string, Front>;
  series: Map<string, Series>; reads: Map<string, TrendRead>; lengths: Lengths; max: number; tally: Tally; onLengths: (next: (cur: Lengths) => Lengths) => void;
}

const Rank = ({ percentile }: { percentile: number }) => <span className="rank" aria-hidden="true"><i style={{ left: `${strip(percentile)}%` }} /></span>;
function Facts({ rows }: { rows: [string, React.ReactNode][] }) {
  return <dl className="facts">{rows.map(([k, v]) => <div className="fact" key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}
const Bar = ({ ctx }: { ctx: ScreenContext }) => (
  <div className="mk-bar"><button type="button" className="text-btn back" onClick={ctx.onBack}><Icon name="nav-arrow-left" />All markets</button>{ctx.switcher}</div>
);

/** The market's code line: `ES · SPY · US indexes`, or `MES · with S&P 500` (the name is a link to the main market) for a smaller listing. */
function CodeLine({ m, ctx }: { m: Market; ctx: ScreenContext }) {
  const { parts, main } = codeLine(m, ctx.lay);
  const bits: React.ReactNode[] = [...parts];
  if (main) bits.push(<>with <a href={`#${main.symbol}`} onClick={(e) => { e.preventDefault(); ctx.onOpen(main.symbol); }}>{main.name}</a></>);
  return <p className="mk-sub">{joinMeta(bits)}</p>;
}

/** An open market. On Prices its own document is fetched (the board holds only the most active contract); on Trend the closes are already here. */
export function MarketScreen({ m, ctx }: { m: Market; ctx: ScreenContext }) {
  return ctx.view === "trend" ? <TrendMarket m={m} ctx={ctx} /> : <PricesMarket m={m} ctx={ctx} />;
}

// ---------------------------------------------------------------------------------------------------------------------
// Prices
// ---------------------------------------------------------------------------------------------------------------------
function PricesMarket({ m, ctx }: { m: Market; ctx: ScreenContext }) {
  const [state, setState] = useState<{ d: Detail | null; fail: Failure | null }>({ d: ctx.details.get(m.symbol) ?? null, fail: null });
  const [tries, setTries] = useState(0);
  useEffect(() => {
    const have = ctx.details.get(m.symbol);
    if (have && have.version === ctx.board.version) { setState({ d: have, fail: null }); return; }
    const ctl = new AbortController();
    setState({ d: null, fail: null });
    getDetail(m.symbol, ctl.signal).then((d) => { ctx.details.set(m.symbol, d); setState({ d, fail: null }); }, (e) => {
      if (ctl.signal.aborted || (e as Error).name === "AbortError") return;
      setState({ d: null, fail: e instanceof FuturesError && e.kind === "signin" ? "signin" : "offline" });
    });
    return () => ctl.abort();
  }, [m.symbol, ctx.board.version, ctx.details, tries]);
  if (state.fail) return <><Bar ctx={ctx} /><Panel kind={state.fail} onRetry={() => setTries((n) => n + 1)} /></>;
  if (!state.d) return <><Bar ctx={ctx} /><header className="mk-head"><h2 className="mk-name">{m.name}</h2><CodeLine m={m} ctx={ctx} /></header><Loading /></>;
  return <PricesBody m={m} d={state.d} ctx={ctx} />;
}

const NAMES_A_CURRENCY = /dollars|cents|euros|pounds|yen|yuan/i;

function PricesBody({ m, d, ctx }: { m: Market; d: Detail; ctx: ScreenContext }) {
  const dp = d.decimals;
  const asOf = ctx.board.as_of;
  const [sel, setSel] = useState<string | null>(null);          // a chosen expiry (null = the most active one)
  const [range, setRange] = useState<"contract" | "front">("contract");
  const [front, setFront] = useState<Front | null>(ctx.fronts.get(m.symbol) ?? null);
  const [all, setAll] = useState(false);
  const ex = d.expiries;
  const chosen = ex.find((e) => e.contract === (sel ?? d.most_active)) ?? ex[0];

  useEffect(() => {        // Front month is fetched only when asked for; a failure puts the contract range back
    if (range !== "front" || front) return;
    const have = ctx.fronts.get(m.symbol);
    if (have) { setFront(have); return; }
    const ctl = new AbortController();
    getFront(m.symbol, ctl.signal).then((f) => { ctx.fronts.set(m.symbol, f); setFront(f); }, (e) => { if (!ctl.signal.aborted && (e as Error).name !== "AbortError") setRange("contract"); });
    return () => ctl.abort();
  }, [range, front, m.symbol, ctx.fronts]);

  const ser = useMemo(() => {
    if (range === "front" && front) return { dates: front.dates, close: front.close, label: "Front month" };
    if (chosen.contract === d.history.contract) return { dates: d.history.dates, close: d.history.close, label: chosen.contract };
    const v = d.curve.contracts[chosen.contract] ?? [], i0 = v.findIndex((x) => x != null);
    return i0 < 0 ? { dates: [], close: [], label: chosen.contract } : { dates: d.curve.dates.slice(i0), close: v.slice(i0) as number[], label: chosen.contract };
  }, [range, front, chosen.contract, d]);
  const lines = useMemo(() => [{ v: ser.close }], [ser]);

  const { shown, toggle: many } = expiryRows(ex, all);
  const p = d.positioning;
  const unit = d.unit ?? "";
  const facts: [string, React.ReactNode][] = [];
  if (d.unit) facts.push(["Unit", d.unit]);
  if (d.currency && !NAMES_A_CURRENCY.test(unit)) facts.push(["Currency", d.currency]);
  if (m.subgroup === "US Treasuries") facts.push(["In 32nds", in32(chosen.price)]);
  if (m.etf) facts.push(["ETF", m.etf]);
  facts.push(["Volume", chosen.volume.toLocaleString("en-US")]);
  if (chosen.open_interest != null) facts.push(["Open interest", chosen.open_interest.toLocaleString("en-US")]);
  const fundsFacts: [string, React.ReactNode][] = p ? [[who(p.participant), funds(p)]] : [];
  if (p) {
    if (p.percentile != null) fundsFacts.push(["Against 3 years", <><Rank percentile={p.percentile} /><span>{ordinal(p.percentile)} percentile</span></>]);
    if (p.change_pts != null) fundsFacts.push(["Since last report", points(p.change_pts)]);
    fundsFacts.push(["Report", dayIn(p.report_date, asOf)]);
  }
  const kids = ctx.lay.kids.get(m.symbol) ?? [];
  const ranges: [string, string][] = [["contract", chosen.contract], ...(d.front ? [["front", "Front month"] as [string, string]] : [])];
  const choose = (contract: string) => { setSel(contract === d.most_active ? null : contract); if (range === "front") setRange("contract"); };
  const dc = dir(chosen.change, dp);

  return (
    <>
      <Bar ctx={ctx} />
      <header className="mk-head">
        <h2 className="mk-name">{m.name}</h2>
        <CodeLine m={m} ctx={ctx} />
        <p className="mk-price">{price(chosen.price, dp)}</p>
        <p className={`mk-chg ${dc}`}><span>{signed(chosen.change, dp)}</span><span>{pct(chosen.change_pct)}</span></p>
        <p className="mk-when">{joinMeta([chosen.contract, month(chosen.expiry), day(chosen.date, true)])}</p>
      </header>
      {(ser.dates.length > 1 || d.front) && (
        <section className="mk-sec mk-chart">
          {ranges.length > 1 && (
            <div className="seg small sans ranges" role="group" aria-label="Chart">
              {ranges.map(([k, l]) => <button key={k} type="button" aria-pressed={range === k} onClick={() => setRange(k as "contract" | "front")}>{l}</button>)}
            </div>
          )}
          {range === "front" && !front ? <Loading /> : (
            <LineChart key={`${range}-${ser.label}`} dates={ser.dates} lines={lines} dp={dp} label={`${m.name}: closes of ${ser.label}`}
              readout={(k, live) => (
                <Readout live={live} date={joinMeta([ser.label, day(ser.dates[k], true)])}
                  items={[{ label: "Close", value: price(ser.close[k], dp) }, { label: "From", value: day(ser.dates[0], true), swatch: null }]} />
              )} />
          )}
        </section>
      )}
      <div className="mk-cols">
        <div className="mk-col">
          {ex.length >= 2 && (
            <section className="mk-sec">
              <h3>Expiries</h3>
              <div className="exp-cols" aria-hidden="true"><span>Expiry</span><span className="n">Price</span><span className="n span2">Change</span><span className="n vol">Volume</span></div>
              <div className="exp-list">
                {shown.map((x) => {
                  const xd = dir(x.change, dp), act = x.contract === d.most_active;
                  return (
                    <button key={x.contract} type="button" className="exp" aria-pressed={x.contract === chosen.contract}
                      aria-label={`${month(x.expiry)}, ${x.contract}${act ? ", most active" : ""}, ${price(x.price, dp)}, ${signed(x.change, dp)}, ${pct(x.change_pct)}`}
                      onClick={() => choose(x.contract)}>
                      <span className="mo">{month(x.expiry)}</span><span className="px">{price(x.price, dp)}</span><span className={`ch ${xd}`}>{signed(x.change, dp)}</span>
                      <span className={`pc ${xd}`}>{pct(x.change_pct)}</span><span className="vol">{x.volume.toLocaleString("en-US")}</span>
                      <span className="cd">{act ? joinMeta([x.contract, "most active"]) : x.contract}</span>
                      <span className="when">{x.date !== d.as_of && x.date !== asOf ? dayIn(x.date, asOf) : ""}</span>
                    </button>
                  );
                })}
              </div>
              {many && <button type="button" className="text-btn exp-all" onClick={() => setAll(!all)}>{all ? `First ${EXPIRIES_FIRST} expiries` : `All ${ex.length} expiries`}<Icon name={all ? "nav-arrow-up" : "nav-arrow-down"} /></button>}
            </section>
          )}
        </div>
        <div className="mk-col">
          {ex.length >= 3 && (
            <section className="mk-sec"><h3>Price by expiry</h3><CurveChart name={m.name} expiries={ex} curve={d.curve} chosen={chosen.contract} dp={dp} onChoose={choose} /></section>
          )}
          {p && <section className="mk-sec"><h3>Funds</h3><Facts rows={fundsFacts} /></section>}
          <section className="mk-sec"><h3>Contract</h3><Facts rows={facts} /></section>
          {kids.length > 0 && <section className="mk-sec"><h3>Also listed</h3><div className="also">{kids.map((k) => <PriceRow key={k.symbol} m={k} asOf={asOf} onOpen={ctx.onOpen} />)}</div></section>}
        </div>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------------------------------------------------
// Trend
// ---------------------------------------------------------------------------------------------------------------------
function TrendMarket({ m, ctx }: { m: Market; ctx: ScreenContext }) {
  const s = ctx.series.get(m.symbol), { lengths } = ctx, dp = m.decimals;
  const r = ctx.reads.get(m.symbol) ?? emptyRead;
  const short = useMemo(() => (s ? sma(s.close, lengths.s) : []), [s, lengths.s]);
  const long = useMemo(() => (s ? sma(s.close, lengths.l) : []), [s, lengths.l]);
  const lines = useMemo(() => (s ? [{ v: s.close }, { v: short, cls: "l2" }, { v: long, cls: "l2 ma50" }] : []), [s, short, long]);
  const kids = ctx.lay.kids.get(m.symbol) ?? [];
  const rows: [string, React.ReactNode][] = [
    ["Close", r.close == null ? "\u2014" : price(r.close, dp)], [`${lengths.s}-day average`, price(r.a, dp)], [`${lengths.l}-day average`, price(r.b, dp)],
    [`${lengths.s}-day vs ${lengths.l}-day`, pct(r.ab)], ["Closes held", s && r.n ? joinMeta([String(r.n), `from ${day(s.dates[0], true)}`]) : "\u2014"],
  ];
  return (
    <>
      <Bar ctx={ctx} />
      <header className="mk-head">
        <h2 className="mk-name">{m.name}</h2>
        <CodeLine m={m} ctx={ctx} />
        <div className="mk-stats">
          <div className="stat-t"><TrendMark trend={r.state} word size={24} /></div>
          <div className="kv"><span className="k">vs {lengths.s}-day</span><span className={`v${r.da == null ? " none" : ""}`}>{pct(r.da)}</span></div>
          <div className="kv"><span className="k">vs {lengths.l}-day</span><span className={`v${r.db == null ? " none" : ""}`}>{pct(r.db)}</span></div>
        </div>
      </header>
      {s && s.close.length > 1 && (
        <section className="mk-sec mk-chart">
          <LineChart trend dates={s.dates} lines={lines} dp={dp} label={`${m.name}: closes with the ${lengths.s}-day and ${lengths.l}-day averages`}
            readout={(k, live) => (
              <Readout live={live} date={joinMeta(["Close", day(s.dates[k], true)])}
                items={[{ label: "Close", value: price(s.close[k], dp) }, { label: `${lengths.s}-day`, value: price(short[k], dp), swatch: "b" },
                  { label: `${lengths.l}-day`, value: price(long[k], dp), swatch: "b dash" }]} />
            )} />
        </section>
      )}
      <div className="mk-lengths"><LengthsControl lengths={lengths} max={ctx.max} tally={ctx.tally} onChange={ctx.onLengths} /></div>
      <div className="mk-cols">
        <div className="mk-col"><section className="mk-sec"><h3>Averages</h3><Facts rows={rows} /></section></div>
        <div className="mk-col">
          {kids.length > 0 && (
            <section className="mk-sec"><h3>Also listed</h3>
              <div className="also"><TrendCols lengths={lengths} />{kids.map((k) => <TrendRow key={k.symbol} m={k} read={ctx.reads.get(k.symbol) ?? emptyRead} lengths={lengths} onOpen={ctx.onOpen} />)}</div>
            </section>
          )}
        </div>
      </div>
    </>
  );
}
