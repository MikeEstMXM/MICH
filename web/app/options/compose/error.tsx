"use client";
import { useEffect } from "react";
import { DRAFT_KEY } from "@/lib/compose-draft";

/** If the composer ever crashes, the draft kept in this browser is the likeliest cause: drop it, so a reload cannot crash the same way. */
export default function ComposeError({ reset }: { error: Error; reset: () => void }) {
  useEffect(() => { try { localStorage.removeItem(DRAFT_KEY); } catch { /* storage blocked */ } }, []);
  return (
    <div className="app">
      <section className="view results">
        <p className="run-fact">Something went wrong on this page</p>
        <p><button type="button" className="btn btn-primary" onClick={reset}>Start over</button></p>
      </section>
    </div>
  );
}
