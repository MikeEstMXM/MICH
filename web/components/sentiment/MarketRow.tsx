import type { Market } from "@/lib/sentiment";
import { codeParts, dayIn, funds, isVolatility, move, ordinal, rowLabel, strip, subParts } from "@/lib/sentiment";
import { joinMeta } from "@/lib/meta";
import { TrendMark } from "./TrendMark";

/** How extreme today's net is against the last 156 weekly reports: lowest at the left, highest at the right. */
export function Rank({ percentile }: { percentile: number }) {
  return <span className="rank" aria-hidden="true"><i style={{ left: `${strip(percentile)}%` }} /></span>;
}

function Funds({ m, asOf, fundsAsOf }: { m: Market; asOf: string; fundsAsOf: string | null }) {
  const p = m.positioning;
  if (!p) return <span className="fu" />;
  const other = fundsAsOf != null && p.report_date !== fundsAsOf;   // an older report: its date stands in for the strip
  return (
    <span className="fu">
      <span className="nt"><span className="fw">funds </span>{funds(p)}</span>
      <span className="rk">
        {p.percentile != null ? <><Rank percentile={p.percentile} /><span className="pc">{ordinal(p.percentile)}</span></>
          : other ? <span className="when">{dayIn(p.report_date, asOf)}</span> : null}
      </span>
    </span>
  );
}

/** One market. A button that opens it in place; or, inside "Also listed", a plain row (no `onToggle`). */
export function MarketRow({ m, asOf, fundsAsOf, open = false, onToggle, hit = false }: {
  m: Market; asOf: string; fundsAsOf: string | null; open?: boolean; onToggle?: () => void; hit?: boolean;
}) {
  const code = codeParts(m, asOf), sub = subParts(m, asOf);
  const mv = (k: "d1" | "d5" | "d21") => <span className={`n ${k}${m.moves[k] == null ? " none" : ""}`}>{move(m.moves[k])}</span>;
  const inner = (
    <>
      <span className="t"><TrendMark trend={m.trend} inv={isVolatility(m)} word /></span>
      <span className="nm"><span>{m.name}</span>{code.length > 0 && <span className="c">{joinMeta(code)}</span>}</span>
      <span className="sub">{joinMeta(sub)}</span>
      <span className="etf">{m.etf ?? ""}</span>
      {mv("d1")}{mv("d5")}{mv("d21")}
      <Funds m={m} asOf={asOf} fundsAsOf={fundsAsOf} />
    </>
  );
  if (!onToggle) return <div className={`mkt${hit ? " hit" : ""}`} id={`k-${m.symbol}`}>{inner}</div>;
  return <button type="button" className="mkt" id={`m-${m.symbol}`} aria-expanded={open} aria-label={rowLabel(m)} onClick={onToggle}>{inner}</button>;
}
