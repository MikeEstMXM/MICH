import { Icon } from "./Icon";

export type Failure = "signin" | "offline";

/** The two states of a private fetch that went wrong: the Access session is gone, or MICH cannot be reached. */
export function Panel({ kind, onRetry }: { kind: Failure; onRetry: () => void }) {
  return kind === "signin" ? (
    <div className="state-panel" role="alert"><h2>Signed out</h2>
      <div className="actions"><button className="btn btn-secondary" onClick={() => location.reload()}>Sign in</button></div></div>
  ) : (
    <div className="state-panel err" role="alert"><Icon name="wifi-off" size={24} /><h2>Can&rsquo;t reach MICH</h2>
      <p>Check your connection, then try again.</p><div className="actions"><button className="btn btn-secondary" onClick={onRetry}><Icon name="refresh-double" />Try again</button></div></div>
  );
}

export function Loading() {
  return <div className="loading-line" style={{ marginTop: "var(--space-8)" }}><span className="loading-disc" aria-hidden="true" />Loading&hellip;</div>;
}
