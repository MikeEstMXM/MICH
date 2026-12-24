import { Fragment } from "react";
import type { Sentiment } from "@/lib/sentiment";
import { HEADING, day, leanAt, leanLabel, whyRows } from "@/lib/sentiment";
import { joinMeta } from "@/lib/meta";
import { Icon } from "../Icon";
import { TrendMark } from "./TrendMark";

/** The answer first: the date line, the reading, how far it leans, and the nine markets that make it (movers first; each opens its market).
 *  Then the search field. Rendered twice (phone: in the page; desktop: the left column); the CSS shows one. */
export function Summary({ doc, onGo, onFind }: { doc: Sentiment; onGo: (symbol: string) => void; onFind: () => void }) {
  const s = doc.summary, ok = s.state !== "unavailable" && s.lean != null;
  return (
    <>
      <section className="sent-sum" aria-label="Summary">
        <p className="meta">{joinMeta([`Prices ${day(doc.as_of, true)}`, doc.positioning_as_of ? `Funds ${day(doc.positioning_as_of)}` : null])}</p>
        <h1>{HEADING[s.state]}</h1>
        {ok && (
          <div className="lean" role="img" aria-label={leanLabel(s.lean!)}>
            <span className={s.state === "safety" ? "on" : ""}>safety</span>
            <span className="track"><span className="mid" /><span className="mark" style={{ left: `${leanAt(s.lean!)}%` }} /></span>
            <span className={s.state === "risk" ? "on" : ""}>risk</span>
          </div>
        )}
        <dl className="why">
          {whyRows(doc).map((row) => (
            <Fragment key={row.label}>
              <dt>{row.label}</dt>
              <dd>
                {row.items.map((it) => (
                  <a key={it.symbol} href={`#${it.symbol}`} onClick={(e) => { e.preventDefault(); onGo(it.symbol); }}>
                    <TrendMark trend={it.trend} size={16} /><span>{it.name}</span>
                  </a>
                ))}
              </dd>
            </Fragment>
          ))}
        </dl>
      </section>
      <div className="sent-find">
        <button className="input search-trigger" type="button" data-find onClick={onFind}><Icon name="search" /><span>Name, code or ETF</span></button>
      </div>
    </>
  );
}
