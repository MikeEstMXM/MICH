import type { Trend } from "@/lib/sentiment";
import { TREND_ICON } from "@/lib/sentiment";
import { Icon } from "../Icon";

/** The trend as an arrow: its direction is the cue and the colour only repeats it. `inv` swaps the colours (volatility: rising is fear).
 *  No trend shows a muted dash. `word` adds the word after the arrow (desktop rows and the facts; the phone's CSS hides it). */
export function TrendMark({ trend, inv = false, word = false, size = 20 }: { trend: Trend | null; inv?: boolean; word?: boolean; size?: 16 | 20 }) {
  if (!trend) return <span className="tr none" aria-hidden="true">{"\u2014"}</span>;
  return (
    <span className={`tr ${trend}${inv ? " inv" : ""}`}>
      <Icon name={TREND_ICON[trend]} size={size} />
      {word && <span className="w">{trend}</span>}
    </span>
  );
}
