# App bar

The small header every MikeEstMXM app carries. It is the homepage's voice at the top of each app: the way back **home** on the left, the app's name in spaced capitals in the middle with the dusk thread under it, and the app's own controls on the right. Sections, if the app has any, sit under it as lowercase words.

```
[mark] home ........... R A D A R ........... [filter]
                         ──────
                gallery   ending   free
```

- Files: `app-bar.css` (the component), `app-bar.html` (specimen, Day and Dusk). Needs `../thread/thread.css`.
- First added 2026-12-09; redrawn 2026-12-10 as the cohesion "splash line" (option B plus the thread). See `docs/decisions.md`.

## Use it

1. Vendor the design system as usual (`styles.css`, `tokens/`, `fonts/`) and add, after `styles.css`: `components/thread/thread.css`, then `components/app-bar/app-bar.css`. Tokens only.
2. Copy `assets/logos/dusk-logo.svg` into the app.
3. Put the bar first in `<body>` (after a skip link, if the app has one):

```html
<header class="appbar appbar--sticky">
  <a class="appbar-home" href="https://g1zoolu.com">
    <img src="/assets/dusk-logo.svg" alt="" width="24" height="24">
    <span>home</span>
  </a>
  <a class="appbar-title" href="/">
    <span class="appbar-name">Radar</span>
    <i class="thread" aria-hidden="true"></i>
  </a>
  <div class="appbar-actions">
    <button class="appbar-icon" type="button" aria-label="Filter">…24px Iconoir svg…</button>
  </div>
  <nav class="appbar-tabs" aria-label="Sections">
    <a href="/" aria-current="page">gallery</a>
    <a href="/ending">ending</a>
    <a href="/free">free</a>
  </nav>
</header>
```

## Rules

- **"home", lowercase, in Lekton.** It is the same word the owner chose ("Home"), set like the homepage's own list. The mark sits beside it in the same link (one tab stop); the mark's `alt` is empty because the word says where it goes.
- **Where home goes:** public apps link to `https://g1zoolu.com`; private apps (behind Cloudflare Access or their own login) link to `https://home.g1zoolu.com`. Set it per app; don't try to detect the visitor.
- **The name** is the app's short name, written in sentence case in the markup ("Radar", "MICH", "Digest") and set in spaced capitals by CSS, centred on the screen. It links to the app's start page and truncates with an ellipsis if it's long; home never shrinks.
- **The thread** sits 8px under the name and is part of the title link. It is always the same 48px dusk line; never recolour it per app.
- **Actions:** icon buttons (`.appbar-icon`, 44px target, 24px Iconoir regular, `ink-muted`, `aria-label` required) or a quiet `.appbar-label` ("private"). Two icons at most on a phone; more go in a menu.
- **Tabs** are optional: the app's top-level sections as lowercase words, centred. The current one gets `aria-current="page"` (ink, accent underline). Three or four at most; they wrap on a narrow phone rather than scroll. If an app's views aren't pages (MICH's build/results), use buttons with `aria-pressed` styled the same way, or plain links with a hash.
- **No border, no shadow, no sky.** The thread is the bar's only line. The bar is 64px, plus the tabs row when there is one, plus the notch inset (`env(safe-area-inset-top)`).
- **Sticky or not:** `appbar--sticky` keeps it in view. Leave it off where the app already has a fixed bar at the bottom (the course lessons).
- **Lining up with content:** set `--appbar-max` to the content width (`--appbar-max: 46rem`) so home and the actions line up with the page; the name stays centred.
- **The homepage has no app bar.** Its splash already says all of this.

## Apps that already have their own header

Courses has a 56px bar with its own mark, the course title in Fraunces, Glossary, "All courses" and a Contents button. It becomes: mark + home to g1zoolu.com; the name is **Courses** (the course title moves into the page as its `h1`); Contents is the one action; Glossary and "Data and methods" move into the course page's own navigation; "All courses" is what the name link already does.
