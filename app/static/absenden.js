// Ein doppelter Tipp auf „Speichern“ soll nichts zweimal eintragen. Formulare mit htmx schützt der
// Server, weil sie den gesehenen Stand mitschicken.
document.addEventListener("submit", (e) => {
  const f = e.target;
  if (e.defaultPrevented || f.method !== "post" || f.hasAttribute("hx-post")) return;
  if (f.dataset.gesendet) return e.preventDefault();
  f.dataset.gesendet = "1";
  setTimeout(() => delete f.dataset.gesendet, 5000);
});
// „Zurück“ zeigt die Seite aus dem Speicher des Browsers, dort darf wieder gesendet werden
addEventListener("pageshow", () => {
  for (const f of document.querySelectorAll("form[data-gesendet]")) delete f.dataset.gesendet;
});
// „Doch nicht“: Was schon eingetippt war, geht beim Speichern nicht mehr mit
document.addEventListener("toggle", (e) => {
  if (e.target.open || !e.target.closest?.(".geheim")) return;
  for (const f of e.target.querySelectorAll("input")) f.value = "";
}, true);
