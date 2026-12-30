// Was aufgeklappt ist, bleibt aufgeklappt, wenn htmx den Teil neu lädt (zum Beispiel alle 30
// Sekunden im Einkauf). Gilt für jedes <details> mit id.
let offen = [];
document.addEventListener("htmx:beforeSwap", (e) => {
  offen = [...e.detail.target.querySelectorAll("details[open][id]")].map((d) => d.id);
});
document.addEventListener("htmx:afterSwap", () => {
  for (const id of offen) document.getElementById(id)?.setAttribute("open", "");
  offen = [];
});
// Ein Link auf ein <details> zeigt es gleich aufgeklappt
const gemeint = location.hash && document.getElementById(location.hash.slice(1));
if (gemeint?.tagName === "DETAILS") {
  gemeint.open = true;
  gemeint.scrollIntoView();
}
