"use client";

/** If the page ever crashes on data it did not expect, say so and let the visitor try again (the rest of the site is untouched). */
export default function SentimentError({ reset }: { error: Error; reset: () => void }) {
  return (
    <div className="app">
      <section className="view results">
        <p className="run-fact">Something went wrong on this page</p>
        <p><button type="button" className="btn btn-primary" onClick={reset}>Try again</button></p>
      </section>
    </div>
  );
}
