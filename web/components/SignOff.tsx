import motto from "../ds/components/sign-off/motto.json";
import { SILHOUETTE_PATH, SILHOUETTE_VIEWBOX } from "@/lib/silhouette";

// The motto text lives in ds/components/sign-off/motto.json (the entry whose id is "current"); never type it here.
const entry = motto.mottos.find((m) => m.id === motto.current) ?? motto.mottos[0];

/** How every page ends: thread, motto, silhouette beside MIKEESTMXM. Markup as in ds/components/sign-off/README.md. */
export function SignOff() {
  return (
    <footer className="signoff" data-app="mich">
      <hr className="thread" />
      <p className="signoff-motto" lang="la" data-motto={entry.id}>{entry.text}</p>
      <p className="signoff-sig">
        <svg className="signoff-fig" viewBox={SILHOUETTE_VIEWBOX} aria-hidden="true" focusable="false"><path fill="currentColor" d={SILHOUETTE_PATH} /></svg>
        <span>MikeEstMXM</span>
      </p>
    </footer>
  );
}
