// Handy und iPad: „Eintragen“ öffnet ein Blatt über der Leiste, ein Tipp auf einen Raum seine
// Aufgaben. Am PC, ohne JavaScript und bei Fehlern sind es gewöhnliche Links.
(() => {
  const leiste = document.querySelector(".zuhause-menue");
  const inhalt = document.getElementById("inhalt");
  if (!leiste || !inhalt) return;
  const klein = matchMedia("(max-width: 63.99rem)");
  const wurzel = document.documentElement;

  const schleier = document.createElement("div");
  schleier.className = "schleier";
  const blatt = document.createElement("div");
  blatt.className = "vonunten";
  blatt.tabIndex = -1;
  blatt.setAttribute("role", "dialog");
  blatt.hidden = true;
  leiste.before(schleier, blatt);

  let eintragen = null, ausloeser = null, geaendert = false, lauf = 0;

  // --- Auf und zu ---------------------------------------------------------------------------
  function markieren(a) {
    for (const x of leiste.querySelectorAll("a[aria-expanded]")) x.setAttribute("aria-expanded", x === a);
  }

  function oeffnen(teil, name, von) {
    blatt.replaceChildren(griff(), ...teil);
    blatt.setAttribute("aria-label", name);
    blatt.style.setProperty("--leiste", `${leiste.offsetHeight}px`);
    blatt.scrollTop = 0;
    ausloeser = von;
    geaendert = false;
    markieren(von);
    if (blatt.hidden) {
      blatt.hidden = false;
      blatt.getBoundingClientRect(); // sonst springt es statt zu gleiten
    }
    wurzel.classList.add("blatt-offen");
    inhalt.inert = true;
    blatt.focus({ preventScroll: true });
  }

  function schliessen(zurueck = true) {
    if (!wurzel.classList.contains("blatt-offen")) return;
    lauf++;
    wurzel.classList.remove("blatt-offen");
    inhalt.inert = false;
    markieren(null);
    const ende = () => { if (!wurzel.classList.contains("blatt-offen")) blatt.hidden = true; };
    setTimeout(ende, 260);
    if (zurueck) ausloeser?.focus({ preventScroll: true });
    if (geaendert) auffrischen();
  }

  function griff() {
    const g = document.createElement("div");
    g.className = "griff";
    return g;
  }

  schleier.addEventListener("click", () => schliessen());
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") schliessen(); });
  addEventListener("pageshow", (e) => { if (e.persisted) schliessen(false); });
  klein.addEventListener("change", () => (klein.matches || schliessen(false)));

  // Nach unten wischen schließt, solange im Blatt nichts zu scrollen ist
  let ab = null;
  blatt.addEventListener("touchstart", (e) => {
    ab = blatt.scrollTop <= 0 && !e.target.closest("input, select") ? e.touches[0].clientY : null;
  }, { passive: true });
  blatt.addEventListener("touchend", (e) => {
    if (ab !== null && e.changedTouches[0].clientY - ab > 70) schliessen();
    ab = null;
  }, { passive: true });

  // --- Reiter -------------------------------------------------------------------------------
  // Die Reihe lässt sich schieben: Die eigene Seite soll gleich zu sehen sein
  for (const a of document.querySelectorAll(".reiter a[aria-current], .seiten a[aria-current]")) {
    const reihe = a.closest("ul"), weite = a.offsetLeft - reihe.offsetLeft;
    reihe.scrollLeft = weite - (reihe.clientWidth - a.offsetWidth) / 2;
  }

  // --- Eintragen ----------------------------------------------------------------------------
  const knopf = leiste.querySelector(".plus a");
  const einfach = (e) => klein.matches && e.button === 0 && !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey);

  const laden = () => (eintragen ??= fetch("/teile/eintragen", { headers: { "HX-Request": "true" } })
    .then((r) => (r.ok && !r.redirected ? r.text() : Promise.reject(new Error(r.status))))
    .catch((f) => { eintragen = null; throw f; }));

  function schritt(was) {
    for (const s of blatt.querySelectorAll("[data-schritt]")) {
      s.hidden = s.dataset.schritt !== was;
      if (s.hidden) continue;
      blatt.setAttribute("aria-label", s.getAttribute("aria-label"));
      // Gleich hier, noch im Tipp: Sonst bleibt am iPhone die Tastatur zu
      (s.querySelector("input:not([type=hidden])") ?? blatt).focus({ preventScroll: true });
    }
  }

  if (knopf) {
    knopf.setAttribute("aria-haspopup", "dialog");
    knopf.setAttribute("aria-expanded", "false");
    knopf.addEventListener("pointerdown", () => { if (klein.matches) laden().catch(() => {}); });
    knopf.addEventListener("click", async (e) => {
      if (!einfach(e)) return;
      e.preventDefault();
      if (wurzel.classList.contains("blatt-offen") && ausloeser === knopf) return schliessen();
      const meiner = ++lauf;
      try {
        const t = document.createElement("div");
        t.innerHTML = await laden();
        if (meiner === lauf) oeffnen([t], "Was möchtest du eintragen?", knopf);
      } catch {
        if (meiner === lauf) location.assign(knopf.href);
      }
    });
  }

  blatt.addEventListener("click", (e) => {
    if (e.target.closest("[data-blatt-zu]")) return schliessen();
    const weiter = e.target.closest("[data-weiter]");
    if (!weiter) return;
    e.preventDefault();
    schritt(weiter.dataset.weiter);
  });

  // Einkauf: Das Blatt bleibt offen, meist fehlt noch etwas
  blatt.addEventListener("submit", async (e) => {
    const f = e.target;
    if (!f.hasAttribute("data-bleibt")) return;
    e.preventDefault();
    e.stopPropagation();
    if (f.dataset.unterwegs) return;
    f.dataset.unterwegs = "1";
    const daten = new FormData(f, e.submitter), meldung = f.querySelector("[role=status]");
    const feld = f.querySelector("input:not([type=hidden])"), was = feld.value.trim();
    meldung.textContent = "";
    let text = "Das hat gerade nicht geklappt. Bitte noch einmal versuchen.", gut = false;
    try {
      const r = await fetch(f.action, { method: "POST", body: new URLSearchParams(daten) });
      const seite = new DOMParser().parseFromString(await r.text(), "text/html");
      gut = r.ok;
      text = gut ? `„${was}“ steht auf der Liste ${e.submitter.textContent.trim()}.`
        : seite.querySelector(".meldung-fehler")?.textContent.trim() || text;
    } catch { /* ohne Netz bleibt der Text oben */ }
    delete f.dataset.unterwegs;
    meldung.textContent = text;
    meldung.classList.toggle("fehler", !gut);
    if (gut) feld.value = "";
    if (gut) document.body.dispatchEvent(new CustomEvent("einkauf"));
    feld.focus({ preventScroll: true });
  });

  // --- Raum ---------------------------------------------------------------------------------
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("a[data-blatt]");
    if (!a || !einfach(e)) return;
    e.preventDefault();
    const meiner = ++lauf;
    a.setAttribute("aria-busy", "true");
    try {
      const r = await fetch(a.dataset.blatt, { headers: { "HX-Request": "true" } });
      if (!r.ok || r.redirected || r.headers.has("HX-Redirect")) throw new Error(r.status);
      const t = document.createElement("div");
      t.innerHTML = await r.text();
      if (meiner !== lauf) return;
      oeffnen([t], a.dataset.name, a);
      htmx.process(t);
    } catch {
      if (meiner === lauf) location.assign(a.href);
    } finally {
      a.removeAttribute("aria-busy");
    }
  });

  blatt.addEventListener("htmx:afterRequest", (e) => {
    if (!e.detail.successful || e.detail.requestConfig.verb === "get") return;
    geaendert = true;
    const form = e.detail.elt.closest("form[data-leeren]");
    if (form && !blatt.querySelector("[role=alert]")) form.reset();
  });

  // Die Kacheln dahinter zeigen danach den neuen Stand, ohne dass die Seite springt
  async function auffrischen() {
    geaendert = false;
    const alt = document.querySelector("[data-blatt-liste]");
    if (!alt) return;
    try {
      const seite = await (await fetch(location.href)).text();
      const neu = new DOMParser().parseFromString(seite, "text/html").querySelector("[data-blatt-liste]");
      const kennung = ausloeser?.getAttribute("href");
      if (!neu) return location.reload();
      alt.replaceWith(document.adoptNode(neu));
      document.querySelector(`[data-blatt-liste] a[href="${kennung}"]`)?.focus({ preventScroll: true });
    } catch { /* dann eben beim nächsten Öffnen */ }
  }
})();
