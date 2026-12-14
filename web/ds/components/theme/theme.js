/* Theme: follow the phone or computer (Day in light mode, Dusk in dark mode).
   Load as a blocking file in <head>, before the stylesheets, so there is no flash of the wrong theme.
   CSP-friendly (a file, not an inline script). There is no switch; an app that has its own
   (MICH) keeps its own script instead of this one. Without JavaScript the page stays Day. */
(function () {
  var root = document.documentElement;
  var mq = window.matchMedia("(prefers-color-scheme: dark)");
  function apply() { root.setAttribute("data-theme", mq.matches ? "dark" : "light"); }
  apply();
  if (mq.addEventListener) mq.addEventListener("change", apply);
})();
