// OpenBüro: tiny progressive enhancements. Everything works without this file.
// Loaded from 'self' only (the CSP forbids inline scripts).
"use strict";

// A submit button with data-busy="…" shows that text and is disabled while the request
// runs (e.g. an AI summary that takes a minute), so nobody clicks twice.
document.addEventListener("submit", function (event) {
  var button = event.target.querySelector("button[data-busy]");
  if (!button || event.defaultPrevented) return;
  button.textContent = button.getAttribute("data-busy");
  button.setAttribute("aria-busy", "true");
  // Disable after the browser has collected the form data.
  setTimeout(function () { button.disabled = true; }, 0);
});
