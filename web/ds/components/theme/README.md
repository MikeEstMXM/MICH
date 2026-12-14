# Theme script

`theme.js` sets `data-theme` on `<html>` from the device's light/dark setting and follows it if it changes, so every app shows Day or Dusk to match the phone. It is the homepage's script (`mh/site/theme.js`), moved here once a second app needed it (Courses, Radar, Digest and Artifacts all gain Dusk with the cohesion work).

```html
<head>
  <script src="/ds/components/theme/theme.js"></script>   <!-- blocking, before the CSS -->
  <meta name="theme-color" content="#faf5ee" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#0a0830" media="(prefers-color-scheme: dark)">
  …
```

- No switch. Apps follow the device. MICH keeps its own toggle and script (it remembers a choice); don't load both.
- Next.js apps: load it with a plain `<script src>` in the root layout's `<head>` (not `next/script` with `afterInteractive`, which runs too late and flashes), and add `suppressHydrationWarning` to `<html>`.
- Without JavaScript the page is Day.
