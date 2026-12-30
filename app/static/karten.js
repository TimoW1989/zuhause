// Karten am PC mit der Tastatur: Leertaste zeigt die Antwort, 1 bis 4 bewertet, Z nimmt zurück.
// Ohne JavaScript geht alles mit den Knöpfen.
(() => {
  const antwort = document.getElementById("antwort");
  antwort?.addEventListener("toggle", () => {
    // Das Bewerten rutscht am Handy sonst unter den Rand
    if (antwort.open) antwort.querySelector("form").scrollIntoView({ block: "nearest" });
  });
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
    if (e.target.closest("input, textarea, select")) return;
    if (e.key.toLowerCase() === "z") {
      const zurueck = document.getElementById("zurueck");
      if (zurueck) e.preventDefault();
      return zurueck?.requestSubmit();
    }
    if (!antwort) return;
    if (e.key === " ") {
      // Auf einem anderen Knopf oder Link drückt die Leertaste diesen
      if (e.target.closest("button, a, summary") && !antwort.contains(e.target)) return;
      if (antwort.open) return;
      e.preventDefault();
      antwort.open = true;
    } else if (antwort.open && /^[1-4]$/.test(e.key)) {
      e.preventDefault();
      antwort.querySelector(`button[value="${e.key}"]`).click();
    }
  });
})();
