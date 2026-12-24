import { Fragment } from "react";
import type { GroupView, Layout, Market } from "@/lib/sentiment";
import { Icon } from "../Icon";
import { joinMeta } from "@/lib/meta";
import { MarketOpen } from "./MarketOpen";
import { MarketRow } from "./MarketRow";

export interface GroupContext {
  asOf: string; fundsAsOf: string | null; lay: Layout; openSym: string | null; hit: string | null;
  moreOpen: ReadonlySet<string>; onMore: (group: string, open: boolean) => void; onRow: (symbol: string) => void;
}

/** One asset group: its tally, the headline markets, and one "N more" that holds the rest by subgroup. The rows of a closed "more" are not rendered at all. */
export function MarketGroup({ g, ctx }: { g: GroupView; ctx: GroupContext }) {
  const row = (m: Market) => {
    const open = ctx.openSym === m.symbol;
    return (
      <Fragment key={m.symbol}>
        <MarketRow m={m} asOf={ctx.asOf} fundsAsOf={ctx.fundsAsOf} open={open} onToggle={() => ctx.onRow(m.symbol)} />
        {open && <MarketOpen m={m} kids={ctx.lay.kids.get(m.symbol) ?? []} asOf={ctx.asOf} fundsAsOf={ctx.fundsAsOf} hit={ctx.hit} />}
      </Fragment>
    );
  };
  const t = g.tally, isOpen = ctx.moreOpen.has(g.name);
  return (
    <section className="sgroup" id={`g-${g.name}`} aria-labelledby={`h-${g.name}`}>
      <div className="sgroup-head"><h2 id={`h-${g.name}`}>{g.name}</h2><span className="tally">{joinMeta([`${t.up} up`, `${t.flat} flat`, `${t.down} down`])}</span></div>
      <div className="mcols" aria-hidden="true">
        <span className="th-t">Trend</span><span /><span className="d-only">ETF</span><span className="n">Day</span><span className="n">Week</span><span className="n">Month</span>
        <span className="d-only n">Funds</span><span className="d-only n">3 years</span>
      </div>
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
