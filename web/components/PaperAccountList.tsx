import type { PaperBook } from "@/lib/paper";
import { etDay, figures } from "@/lib/paper";
import { fdm, pct, usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";

const DASH = "\u2014";

/** The account: each running strategy with its return and SPY's since it started, unallocated cash as the quiet last row.
 *  The picker's rows again (`.strat-cols` / `.strat-list` / `.strat-row`); on desktop it sits in the left column. */
export function PaperAccountList({ books, ids, unallocated }: { books: PaperBook[]; ids: Map<number, string>; unallocated: number }) {
  const codes = books.map((b) => b.code), dup = (b: PaperBook) => codes.filter((c) => c === b.code).length > 1;
  return (
    <div className="acct">
      {books.length > 0 && <div className="strat-cols"><span>Running</span><span>Return</span><span>SPY</span></div>}
      <ul className="strat-list">
        {books.map((b) => {
          const f = figures(b);
          return (
            <li key={b.id}>
              <a className="strat-row" href={`#${ids.get(b.id)}`}>
                <span className="who"><span className="nm">{b.label}</span><span className="code">{dup(b) ? joinMeta([usd(f.value), `from ${fdm(etDay(b.started))}`]) : usd(f.value)}</span></span>
                <span className="n">{f.ret == null ? DASH : pct(f.ret)}</span>
                <span className="n dd">{f.spy == null ? DASH : pct(f.spy)}</span>
              </a>
            </li>
          );
        })}
        <li>
          <div className="strat-row bench"><span className="who"><span className="nm">Unallocated</span><span className="code">{usd(unallocated)}</span></span><span className="n" /><span className="n dd" /></div>
        </li>
      </ul>
    </div>
  );
}
