// Ziehen mit der Maus: auf eine Zeile ordnet neu, auf ein Jahr verschiebt. Ohne Maus gibt es Knöpfe.
let zieh = "";
const ziel = (e) => e.target.closest?.("[data-zieh], [data-jahrziel]");
const leeren = () => document.querySelectorAll(".ziel").forEach((x) => x.classList.remove("ziel"));
document.addEventListener("dragstart", (e) => {
  const zeile = e.target.closest?.("[data-zieh]");
  if (!zeile || e.target !== zeile) return;
  zieh = zeile.dataset.zieh;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", zieh);
});
document.addEventListener("dragover", (e) => {
  const t = ziel(e);
  if (!zieh || !t) return;
  e.preventDefault();
  leeren();
  t.classList.add("ziel");
});
document.addEventListener("drop", (e) => {
  const t = ziel(e);
  if (!zieh || !t) return;
  e.preventDefault();
  const teil = document.getElementById("plan").dataset.teil;
  const { jahrziel, zieh: vor } = t.dataset;
  const values = jahrziel ? { jahr: jahrziel, teil } : { vor, teil };
  const pfad = `/projekte/plan/${zieh}${jahrziel ? "" : "/platz"}`;
  htmx.ajax("POST", pfad, { values, target: "#plan", select: "#plan", swap: "outerHTML" });
  zieh = "";
  leeren();
});
document.addEventListener("dragend", () => {
  zieh = "";
  leeren();
});
