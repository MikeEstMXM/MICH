# Thread and separator dot

Two small marks that repeat on every page, so each app reads as part of the same hand.

- Files: `thread.css` (both marks). See them in `components/specimen.html` (Day and Dusk).
- Added 2026-12-10 with the cohesion style. See `docs/decisions.md`.

## The thread

A 48 × 2px line of the dusk palette in sky order, cool on the left and warm on the right (`--gradient-dusk`). It is the same in every app, in Day and Dusk.

```html
<hr class="thread thread--centre">           <!-- an <hr> is fine: it is a divider -->
<i class="thread" aria-hidden="true"></i>    <!-- or a decorative inline element -->
```

It appears in exactly three places:

1. **The app bar**, 8px under the app's name (built into `components/app-bar`).
2. **The homepage**, in place of the first grey hairline under MIKEESTMXM, at the hairline's spacing (24px above and below), so the splash keeps its proportions. The second hairline (between the public and private lists) stays grey: one thread per page at the top.
3. **The sign-off**, opening it (built into `components/sign-off`).

Don't use it anywhere else: not as a section divider, a progress bar, a loading line or an underline. It stays 48px. It never changes colour per app or with the time of day.

## The separator dot

The one separator for items on a line: `sat 12 oct · 19:30 · the old vic`. A bold round dot in `accent` (horizon red in Day, amber in Dusk).

```html
<span class="meta">sat 12 oct <span class="sep-dot">·</span> 19:30 <span class="sep-dot">·</span> the old vic</span>
```

- **Keep the `·` inside the span.** CSS hides the character and draws the dot, but copied text, plain-text emails, the EPUB and screen readers still get a normal separator.
- Use `sep-dot--lg` beside 17px text (`numeric`, `body`); the default 4px suits 15px `meta`.
- It replaces every other in-line separator: ` · `, ` | `, ` / ` and ` — ` between items. It does not replace an en dash in a range (`12–14 oct`) or the arrow in a period (`8 dec 2021 → 8 dec 2026`).
- Where text is built as one string (a template literal, a Python f-string), add a small helper that joins parts with the span rather than hand-writing it each time.
