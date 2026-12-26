/* Runs before the page is drawn, so a dark-mode user never sees a white flash.
   The choice is saved in this browser only; the first time, the computer's
   own light/dark setting is used. */
(function () {
  var theme = null;
  try { theme = localStorage.getItem("snaproll-theme"); } catch (e) { /* private mode */ }
  if (theme !== "dark" && theme !== "light") {
    theme = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  document.documentElement.setAttribute("data-theme", theme);
})();
