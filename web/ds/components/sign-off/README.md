# Sign-off

How every MikeEstMXM page ends: the dusk thread, the motto, then the small silhouette beside MIKEESTMXM.

```
        ──────
   dum spiro spero
  ⟨fig⟩ M I K E E S T M X M
```

- Files: `sign-off.css` (the component), `motto.json` (the motto's text: the one shared source), `../specimen.html` (Day and Dusk).
- Needs `components/thread/thread.css` and `assets/logos/silhouette.svg` (inline it so it takes the text colour).
- Added 2026-12-10 with the cohesion style. See `docs/decisions.md`.

## Use it

Put it last in `<main>` (or as the page's `<footer>`), after the content:

```html
<footer class="signoff" data-app="radar">
  <hr class="thread">
  <p class="signoff-motto" lang="la" data-motto="spero">dum spiro spero</p>
  <p class="signoff-sig">
    <svg class="signoff-fig" viewBox="70 104 420 568" aria-hidden="true" focusable="false"><path fill="currentColor" d="…from assets/logos/silhouette.svg…"/></svg>
    <span>MikeEstMXM</span>
  </p>
</footer>
```

- **The motto's text comes from `motto.json`**, never typed into an app. Read the entry whose `id` is `current` and render its `text` at build or render time. Put the entry's id in `data-motto` and the app's short name in `data-app` on the footer; a later version may use them (see below).
- **The motto is lowercase Latin, shown as-is.** No translation anywhere: no `title`, no tooltip, no hover or tap-to-reveal, no `aria-label`. Screen readers read the Latin; `lang="la"` tells them which language it is.
- **The name** is written `MikeEstMXM` in the markup and set in capitals by CSS, so screen readers say it as a word. It is one word, never split.
- **Don't** add a per-app line, a link list, a copyright line or a "back to top" to the sign-off. If an app needs a footer with links (settings, sign out), put it above the sign-off.
- **The homepage has no sign-off.** The whole splash is the signature already.
- **Empty states** stay plain and quiet ("No events this week.", "Nothing here yet."). The motto lives in the sign-off only.
- **Dusk:** the motto stays `ink`, the name `ink-muted`, and the figure takes the amber `glow`, as if lit from behind.

## Later: more than one motto (designed, not built)

The motto will later rotate through variations of *dum spiro ___*. The plan, so apps never change:

1. `motto.json` gains more entries (`{ "id": "…", "text": "dum spiro …" }`) and a `"pick"` rule: `"current"` (today), `"daily"` (by date), or `"per-app"` (an `"apps": { "radar": "…" }` map, falling back to `current`).
2. A tiny shared reader ships next to the file (`motto.js` for the browser and Next.js, `motto.py` for the Python-built sites) that takes `{ app, date }` and returns an entry. Apps that render the footer server-side call it; static sites load `motto.js`, which rewrites `[data-motto]` text using the footer's `data-app`.
3. The text an app renders today stays the fallback, so a page without the script still says *dum spiro spero*.
