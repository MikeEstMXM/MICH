import type { PaperState } from "@/lib/paper";
import { etDay, etWhen } from "@/lib/paper";
import { usd } from "@/lib/format";
import { joinMeta } from "@/lib/meta";

/** The account's state as one plain line with a muted line under it: no icon, no tint, no banner. Nothing when all is well. */
export function PaperStatus({ state }: { state: PaperState }) {
  const today = etDay(new Date().toISOString()), s = state.status;
  if (s.needs_reinit) {
    const a = s.new_account;
    return (
      <div className="paper-status" role="status">
        <span className="t">{joinMeta(["Paper account reset", "Start paused"])}</span>
        {a && <span className="d">{joinMeta([a.number ? `New account ${a.number}` : "", a.cash != null ? usd(a.cash) : ""])}</span>}
      </div>
    );
  }
  if (s.out_of_sync) {
    return (
      <div className="paper-status" role="status">
        <span className="t">{joinMeta(["Out of sync with Alpaca", "Start paused"])}</span>
        {s.since && <span className="d">Since {etWhen(s.since, "")}</span>}
      </div>
    );
  }
  if (!state.trader.alive) {
    return (
      <div className="paper-status" role="status">
        <span className="t">{joinMeta(["Trader not reporting", "Start paused"])}</span>
        <span className="d">Last report {etWhen(state.generated_at, today)}</span>
      </div>
    );
  }
  return null;
}
