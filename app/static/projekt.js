// Große Projekte am Handy: immer nur ein Abschnitt. Welcher, sagt die Adresse (#kosten), damit
// Links, „Zurück“ und das Speichern dort landen, wo man war. Ohne JavaScript steht alles da.
(() => {
  const reihe = document.querySelector(".sprung");
  if (!reihe) return;
  const teile = () => document.querySelectorAll("[data-teil]");
  let teil = "stand";

  function zeigen(springen) {
    const ziel = location.hash.length > 1 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    teil = (ziel && ziel.closest("[data-teil]")?.dataset.teil) || "stand";
    for (const t of teile()) t.classList.toggle("anderer-teil", t.dataset.teil !== teil);
    for (const a of reihe.querySelectorAll("a")) {
      if (a.hash === `#${teil}`) {
        a.setAttribute("aria-current", "true");
        const ul = a.closest("ul");
        ul.scrollLeft = a.offsetLeft - ul.offsetLeft - (ul.clientWidth - a.offsetWidth) / 2;
      } else a.removeAttribute("aria-current");
    }
    if (springen && matchMedia("(max-width: 40rem)").matches) {
      if (ziel && !ziel.hasAttribute("data-teil") && ziel.id !== "stand") ziel.scrollIntoView();
      else scrollTo(0, 0);
    }
  }
  addEventListener("hashchange", () => zeigen(true));
  zeigen(Boolean(location.hash));
  // Nach dem Speichern steht oben, was geschah: Das geht dem Sprung zum Abschnitt vor
  if (document.querySelector("main > .meldung[role]")) {
    const hoch = () => scrollTo(0, 0);
    hoch();
    addEventListener("load", () => requestAnimationFrame(hoch), { once: true });
  }
})();
