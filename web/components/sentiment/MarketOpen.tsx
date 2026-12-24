import type { Market } from "@/lib/sentiment";
import { dayIn, funds, isVolatility, ordinal, points, who } from "@/lib/sentiment";
import { MarketChart } from "./MarketChart";
import { MarketRow, Rank } from "./MarketRow";
import { TrendMark } from "./TrendMark";

/** An open market, right under its row: the year as a chart, the trend and the fund positioning as facts, and its smaller listings. */
export function MarketOpen({ m, kids, asOf, fundsAsOf, hit }: { m: Market; kids: Market[]; asOf: string; fundsAsOf: string | null; hit: string | null }) {
  const p = m.positioning;
  const facts: [string, React.ReactNode][] = [["Trend", <TrendMark key="t" trend={m.trend} inv={isVolatility(m)} word />]];
  if (p) {
    facts.push([who(p.participant), funds(p, true)]);
    if (p.percentile != null) facts.push(["Against 3 years", <><Rank percentile={p.percentile} /><span>{ordinal(p.percentile)} percentile</span></>]);
    if (p.change_pts != null) facts.push(["Since last report", points(p.change_pts)]);
    if (fundsAsOf != null && p.report_date !== fundsAsOf) facts.push(["Report", dayIn(p.report_date, asOf)]);
  }
  return (
    <div className="mopen" id={`open-${m.symbol}`}>
      <div className="side-chart"><MarketChart m={m} /></div>
      <div className="side-facts">
        <dl className="facts">{facts.map(([k, v]) => <div className="fact" key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
        {kids.length > 0 && (
          <>
            <h3>Also listed</h3>
            <div className="also">{kids.map((k) => <MarketRow key={k.symbol} m={k} asOf={asOf} fundsAsOf={fundsAsOf} hit={hit === k.symbol} />)}</div>
          </>
        )}
      </div>
    </div>
  );
}
