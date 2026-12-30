// Handy und iPad: Ein Tipp in die Leiste öffnet darüber die Unterseiten des Bereichs, ein Tipp auf
// einen Raum seine Aufgaben. Am PC, ohne JavaScript und bei Fehlern sind es gewöhnliche Links.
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

  let menue = null, ausloeser = null, geaendert = false, lauf = 0;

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
  klein.addEventListener("change", () => (klein.matches ? laden() : schliessen(false)));

  // Nach unten wischen schließt, solange im Blatt nichts zu scrollen ist
  let ab = null;
  blatt.addEventListener("touchstart", (e) => {
    ab = blatt.scrollTop <= 0 && !e.target.closest("input, select") ? e.touches[0].clientY : null;
  }, { passive: true });
  blatt.addEventListener("touchend", (e) => {
    if (ab !== null && e.changedTouches[0].clientY - ab > 70) schliessen();
    ab = null;
  }, { passive: true });

  // --- Unterseiten --------------------------------------------------------------------------
  const pfad = location.pathname.replace(/(.)\/$/, "$1");
  const drin = (ziel) => pfad === ziel || pfad.startsWith(`${ziel}/`);

  function zeigen(ziel, von) {
    const teil = menue?.querySelector(`[data-menue="${ziel}"]`);
    if (!teil) return false;
    const kopie = teil.cloneNode(true);
    oeffnen([kopie], teil.getAttribute("aria-label"), von);
    return true;
  }

  const laden = () => menue || fetch("/teile/menue", { headers: { "HX-Request": "true" } })
    .then((r) => (r.ok && !r.redirected ? r.text() : Promise.reject(new Error(r.status))))
    .then((t) => {
      menue = document.createElement("div");
      menue.innerHTML = t;
      for (const teil of menue.children) {
        // Der längste passende Weg gewinnt: /haushalt/einkauf vor /haushalt
        const links = [...teil.querySelectorAll(".blatt-liste a")];
        const hier = links.filter((a) => drin(a.getAttribute("href")))
          .sort((a, b) => b.getAttribute("href").length - a.getAttribute("href").length)[0];
        hier?.setAttribute("aria-current", "page");
        const a = leiste.querySelector(`a[href="${teil.dataset.menue}"]`);
        a?.setAttribute("aria-haspopup", "dialog");
        a?.setAttribute("aria-expanded", "false");
      }
    })
    .catch(() => wurzel.classList.add("ohne-blatt"));
  if (klein.matches) laden(); // am PC gibt es das Menü nicht

  const einfach = (e) => klein.matches && e.button === 0 && !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey);

  leiste.addEventListener("click", (e) => {
    const a = e.target.closest("a");
    if (!a || !einfach(e)) return;
    const offen = wurzel.classList.contains("blatt-offen") && ausloeser === a;
    let ziel = a.getAttribute("href");
    if (offen) {
      e.preventDefault();
      return schliessen();
    }
    if (ziel === "/mehr") {
      // Wer schon in einem Bereich hinter „Mehr“ ist, will meist dessen Unterseiten
      const hier = menue?.querySelector('[data-menue="/mehr"] a[data-tiefer][aria-current]');
      ziel = hier?.getAttribute("href") ?? ziel;
    }
    if (zeigen(ziel, a)) e.preventDefault();
  });

  blatt.addEventListener("click", (e) => {
    if (e.target.closest("[data-blatt-zu]")) return schliessen();
    const zurueck = e.target.closest("[data-menue-zurueck]"), tiefer = e.target.closest("a[data-tiefer]");
    if (zurueck) zeigen("/mehr", ausloeser);
    else if (tiefer && einfach(e) && zeigen(tiefer.getAttribute("href"), ausloeser)) e.preventDefault();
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
