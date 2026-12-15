"use client";
import type { OptionsResult } from "@/lib/options";
import { benchName } from "@/lib/options";
import type { OverlayGroup } from "@/lib/overlay";
import { joinMeta } from "@/lib/meta";
import { Icon } from "../Icon";
import type { Overlay } from "@/lib/types";
import { ChartBlock, Headline, StatsGrid } from "../ResultParts";

/** The skeleton of /options: a run is on its way and there is nothing to show yet. */
export function ResultSkeleton() {
  return (
    <section className="cmp-result" id="res" aria-busy="true" aria-label="Result">
      <div className="skel" style={{ height: 20, width: "60%" }} />
      <div className="skel" style={{ height: 48, width: "45%", marginTop: "var(--space-2)" }} />
      <div className="skel" style={{ height: "var(--sim-chart-h)", marginTop: "var(--space-6)" }} />
      <div className="stats">{[0, 1, 2, 3].map((i) => <div className="stat" key={i}><div className="skel" style={{ height: 14, width: "60%" }} /><div className="skel" style={{ height: 26, width: "70%", marginTop: 8 }} /></div>)}</div>
    </section>
  );
}

/** The overlay choice: None, then this index's built-ins and Mine, then one group per other index that covers the run's dates (its buy and hold, its strategies).
 *  A choice that cannot be laid over these dates stays listed but cannot be picked. */
function OverlaySelect({ groups, value, can, onChange, loading }: { groups: OverlayGroup[]; value: string; can: (key: string) => boolean; onChange: (key: string) => void; loading: boolean }) {
  return (
    <div className="overlay-row">
      <label className="label" htmlFor="cmp-overlay">Overlay</label>
      <span className={`input select${loading ? " loading" : ""}`} aria-busy={loading || undefined}>
        <select id="cmp-overlay" value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="">None</option>
          {groups.map((g) => <optgroup key={g.label} label={g.label}>{g.items.map((o) => <option key={o.key} value={o.key} disabled={!can(o.key)}>{o.text}</option>)}</optgroup>)}
        </select>
        <Icon name="nav-arrow-down" />
      </span>
    </div>
  );
}

/** The result of a run: the /options result (no Settings: the composer above is the settings) with an overlay choice between headline and charts.
 *  After a change it stays, dimmed, with `Before your last change \u00b7 Run again`. */
export function ComposeResult({ result, groups, can, stale, running, overlay, overlayLoading, overlayKey, onOverlay, onRunAgain, log, setLog }: {
  result: OptionsResult; groups: OverlayGroup[]; can: (key: string) => boolean; stale: boolean; running: boolean; overlay: Overlay | null; overlayLoading: boolean; overlayKey: string;
  onOverlay: (key: string) => void; onRunAgain: () => void; log: boolean; setLog: (v: boolean) => void;
}) {
  const p = result.stats.portfolio, b = result.stats.benchmark, bench = benchName(result);
  return (
    <section className={`cmp-result${stale ? " stale" : ""}`} id="res" aria-label="Result" aria-busy={running || undefined}>
      {stale && !running && <p className="run-fact">{joinMeta(["Before your last change", <button key="r" type="button" className="text-btn" onClick={onRunAgain}>Run again</button>])}</p>}
      <Headline amount={result.amount} from={result.range.from} to={result.range.to} p={p} b={b} bench={bench} overlay={overlay} />
      {groups.length > 0 && <OverlaySelect groups={groups} value={overlayKey} can={can} onChange={onOverlay} loading={overlayLoading} />}
      <ChartBlock key={`${result.range.from}|${result.range.to}`} amount={result.amount} series={result.series} p={p} bench={bench} seriesLabel="Strategy" events={[]} hint={false} benchDrawdown
        log={log} setLog={setLog} chartLabel={`Growth of the strategy against ${bench}`} overlay={overlay} />
      <StatsGrid p={p} b={b} bench={bench} minYears={0.95} overlay={overlay} />
    </section>
  );
}
