// Kochansicht: ein Schritt nach dem anderen, Wecker, und der Bildschirm bleibt an. Ohne JavaScript
// stehen alle Schritte untereinander.
(() => {
  const kochen = document.getElementById("kochen");
  const schritte = [...document.querySelectorAll(".kochschritt")];
  const fuss = document.querySelector(".kochen-fuss");
  if (!kochen || !schritte.length || !fuss) return;

  // --- Schritte -----------------------------------------------------------------------------
  const [zurueck, weiter] = fuss.querySelectorAll("button"), fertig = fuss.querySelector("a");
  let hier = 0;
  const ausAdresse = () => {
    const nr = Number((location.hash.match(/^#schritt-(\d+)$/) || [])[1] || 1);
    return Math.min(Math.max(nr, 1), schritte.length) - 1;
  };
  function zeigen(nr) {
    hier = nr;
    schritte.forEach((s, i) => { s.hidden = i !== nr; });
    zurueck.disabled = nr === 0;
    weiter.hidden = nr === schritte.length - 1;
    fertig.hidden = !weiter.hidden;
  }
  fuss.addEventListener("click", (e) => {
    const knopf = e.target.closest("button");
    if (!knopf) return;
    zeigen(hier + Number(knopf.dataset.richtung));
    history.replaceState(null, "", `#schritt-${hier + 1}`); // nach dem Neuladen geht es hier weiter
    scrollTo(0, 0);
    schritte[hier].focus({ preventScroll: true });
  });
  addEventListener("hashchange", () => zeigen(ausAdresse()));
  kochen.classList.add("einzeln");
  fuss.hidden = false;
  zeigen(ausAdresse());

  // --- Wecker -------------------------------------------------------------------------------
  // Gemerkt wird das Ende, nicht der Rest: So stimmt die Zeit auch nach Neuladen oder Standby.
  const liste = document.getElementById("wecker"), ablage = `wecker-${kochen.dataset.rezept}`;
  let wecker = [], ton = null;
  try { wecker = JSON.parse(sessionStorage.getItem(ablage)) || []; } catch { /* dann eben leer */ }
  const merken = () => {
    try { sessionStorage.setItem(ablage, JSON.stringify(wecker)); } catch { /* nur bis zum Neuladen */ }
  };

  function piepen() {
    if (!ton || ton.state !== "running") return;
    for (let i = 0; i < 3; i++) {
      const o = ton.createOscillator(), laut = ton.createGain(), ab = ton.currentTime + i * 0.35;
      o.frequency.value = 880;
      laut.gain.setValueAtTime(0.25, ab);
      laut.gain.exponentialRampToValueAtTime(0.001, ab + 0.28);
      o.connect(laut).connect(ton.destination);
      o.start(ab);
      o.stop(ab + 0.3);
    }
  }

  const uhr = (s) => (s >= 3600 ? `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}` : `${Math.floor(s / 60)}`)
    + `:${String(s % 60).padStart(2, "0")}`;

  function aufbauen() {
    liste.replaceChildren(...wecker.map((w) => {
      const li = document.createElement("li"), text = document.createElement("span");
      const stopp = document.createElement("button");
      stopp.type = "button";
      stopp.className = "knopf";
      stopp.textContent = "Stoppen";
      stopp.setAttribute("aria-label", `Wecker für Schritt ${w.schritt} stoppen`);
      stopp.addEventListener("click", () => {
        wecker = wecker.filter((x) => x !== w);
        merken();
        aufbauen();
      });
      li.append(text, stopp);
      return li;
    }));
    liste.hidden = !wecker.length;
    ticken();
  }

  function ticken() {
    const jetzt = Date.now();
    wecker.forEach((w, i) => {
      const li = liste.children[i], rest = Math.ceil((w.ende - jetzt) / 1000);
      if (rest > 0) {
        li.firstChild.textContent = `Schritt ${w.schritt}: noch ${uhr(rest)}`;
        return;
      }
      if (!li.classList.contains("um")) {
        li.classList.add("um");
        li.firstChild.setAttribute("role", "alert");
        li.firstChild.textContent = `Schritt ${w.schritt}: Die Zeit ist um`;
      }
      if (-rest < 60 && rest % 3 === 0) piepen(); // eine Minute lang, dann gibt er Ruhe
    });
  }

  for (const s of document.querySelectorAll(".stellen")) s.hidden = false;
  kochen.addEventListener("click", (e) => {
    // Töne erlaubt der Browser erst nach einem Tipp
    ton ??= window.AudioContext ? new AudioContext() : null;
    if (ton?.state === "suspended") ton.resume();
    const knopf = e.target.closest("[data-minuten]");
    if (!knopf) return;
    const schritt = schritte.indexOf(knopf.closest(".kochschritt")) + 1;
    wecker.push({ schritt, ende: Date.now() + Number(knopf.dataset.minuten) * 60000 });
    merken();
    aufbauen();
  });
  aufbauen();
  setInterval(ticken, 1000);

  // --- Bildschirm anlassen ------------------------------------------------------------------
  const wach = () => {
    if (document.visibilityState === "visible") navigator.wakeLock?.request("screen").catch(() => {});
  };
  document.addEventListener("visibilitychange", wach);
  wach();
})();
