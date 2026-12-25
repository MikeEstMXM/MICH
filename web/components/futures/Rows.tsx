"use client";
import { Fragment, memo } from "react";
import { dir, pct, price, priceLabel, priceSub, signed, TREND_ICON, type GroupView, type Layout, type Market } from "@/lib/futures";
import type { Lengths, Tally, TrendRead, Trend } from "@/lib/futures-trend";
import { tally as tallyOf } from "@/lib/futures-trend";
import { joinMeta } from "@/lib/meta";
import { Icon } from "../Icon";

/** The trend as an arrow: its direction is the cue and the colour only repeats it. No trend shows a muted dash. `word` adds the word after the arrow. */
export function TrendMark({ trend, word = false, size = 20 }: { trend: Trend | null; word?: boolean; size?: 16 | 20 | 24 }) {
  if (!trend) return <span className="tr none" aria-hidden="true">{"\u2014"}</span>;
  return (
    <span className={`tr ${trend}`}>
      <Icon name={TREND_ICON[trend]} size={size} />
      {word && <span className="w">{trend}</span>}
    </span>
  );
}

/** A Prices row: name and price on top, code and contract month under, the day's change beside it. The price is the largest text in it. */
export const PriceRow = memo(function PriceRow({ m, asOf, current, onOpen }: { m: Market; asOf: string; current?: boolean; onOpen: (symbol: string) => void }) {
  const dp = m.decimals, d = dir(m.change, dp);
  return (
    <button type="button" className="prow" data-sym={m.symbol} aria-current={current ? "true" : undefined} aria-label={priceLabel(m, asOf)} onClick={() => onOpen(m.symbol)}>
      <span className="nm">{m.name}</span>
      <span className="px">{price(m.price, dp)}</span>
      <span className="sub">{joinMeta(priceSub(m, asOf))}</span>
      <span className={`ch ${d}`}>{signed(m.change, dp)}<span className="pc">{pct(m.change_pct)}</span></span>
    </button>
  );
});

/** A Trend row: the arrow, the name, and how far the close sits from the short and the long average. */
export const TrendRow = memo(function TrendRow({ m, read, lengths, current, onOpen }: { m: Market; read: TrendRead; lengths: Lengths; current?: boolean; onOpen: (symbol: string) => void }) {
  return (
    <button type="button" className="trow" data-sym={m.symbol} aria-current={current ? "true" : undefined} aria-label={trendLabel(m, read, lengths)} onClick={() => onOpen(m.symbol)}>
      <span className="t"><TrendMark trend={read.state} /></span>
      <span className="nm">{m.name}</span>
      <span className={`n da${read.da == null ? " none" : ""}`}>{pct(read.da)}</span>
      <span className={`n db${read.db == null ? " none" : ""}`}>{pct(read.db)}</span>
      <span className="sub">{joinMeta([m.symbol, m.etf])}</span>
    </button>
  );
});
export const trendLabel = (m: Market, r: TrendRead, l: Lengths) => `${m.name}, ${r.state ? `trend ${r.state}` : "no trend"}, ${l.s}-day ${pct(r.da)}, ${l.l}-day ${pct(r.db)}`;

/** The two column heads of the Trend rows. */
export function TrendCols({ lengths }: { lengths: Lengths }) {
  return <div className="tcols" aria-hidden="true"><span /><span /><span className="n">vs {lengths.s}-day</span><span className="n">vs {lengths.l}-day</span></div>;
}

export interface ListContext {
  view: "prices" | "trend"; asOf: string; lay: Layout; lengths: Lengths; reads: Map<string, TrendRead>; moreOpen: ReadonlySet<string>;
  /** the symbol whose row is marked (the open market, or the main market of an open smaller listing) */
  currentRow: string | null; onMore: (group: string, open: boolean) => void; onOpen: (symbol: string) => void;
}
export const emptyRead: TrendRead = { state: null, close: null, a: null, b: null, da: null, db: null, ab: null, n: 0 };

/** One asset group: the headline markets, and one "N more" that holds the rest by subgroup. The rows of a closed "more" are not rendered at all.
 *  On Trend the head also counts the group's up, flat and down markets. */
export function Group({ g, ctx }: { g: GroupView; ctx: ListContext }) {
  const trend = ctx.view === "trend";
  const row = (m: Market) => trend
    ? <TrendRow key={m.symbol} m={m} read={ctx.reads.get(m.symbol) ?? emptyRead} lengths={ctx.lengths} current={ctx.currentRow === m.symbol} onOpen={ctx.onOpen} />
    : <PriceRow key={m.symbol} m={m} asOf={ctx.asOf} current={ctx.currentRow === m.symbol} onOpen={ctx.onOpen} />;
  const isOpen = ctx.moreOpen.has(g.name);
  const t: Tally | null = trend ? tallyOf(g.main.map((m) => (ctx.reads.get(m.symbol) ?? emptyRead).state)) : null;
  return (
    <section className="sgroup" id={`g-${g.name}`} aria-labelledby={`h-${g.name}`}>
      <div className="sgroup-head">
        <h2 id={`h-${g.name}`}>{g.name}</h2>
        {t && <span className="tally">{joinMeta([`${t.up} up`, `${t.flat} flat`, `${t.down} down`])}</span>}
      </div>
      {trend && <TrendCols lengths={ctx.lengths} />}
      {g.head.map(row)}
      {g.more > 0 && (
        <details className="more" open={isOpen} onToggle={(e) => ctx.onMore(g.name, e.currentTarget.open)}>
          <summary>{g.more} more {g.noun}<Icon name="nav-arrow-down" /></summary>
          {isOpen && g.subs.map((s) => (
            <Fragment key={s.name}>
              <h3 className="subhead">{s.label}</h3>
              {s.rows.map(row)}
            </Fragment>
          ))}
        </details>
      )}
    </section>
  );
}
