// Rezept weitergeben und Foto hochladen. Ohne JavaScript bleiben „PDF laden“, „Drucken“ (öffnet das
// PDF in einem neuen Tab) und der Knopf „Hochladen“.
(() => {
  // --- Foto ---------------------------------------------------------------------------------
  document.addEventListener("change", (e) => {
    const form = e.target.closest?.("form[data-foto]"), datei = e.target.files?.[0];
    if (!form || !datei) return;
    const stand = form.parentElement.querySelector("[data-stand]");
    if (datei.size > 25 * 1024 * 1024) {
      stand.textContent = "Das Foto ist zu groß, höchstens 25 MB.";
      e.target.value = "";
      return;
    }
    stand.textContent = "Das Foto wird gespeichert …";
    form.requestSubmit();
  });

  // --- PDF ----------------------------------------------------------------------------------
  const TYP = "application/pdf";
  const finger = matchMedia("(pointer: coarse)").matches;
  // Vom Home-Bildschirm gestartet zeigt iOS ein PDF ohne Weg zurück. Dort läuft alles über das
  // Teilen-Menü, darin stehen auch „Drucken“ und „In Dateien sichern“.
  const alsApp = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
  const kannTeilen = (() => {
    try {
      return Boolean(navigator.canShare?.({ files: [new File(["x"], "x.pdf", { type: TYP })] }));
    } catch { return false; }
  })();
  const nurTeilen = kannTeilen && finger && alsApp;

  function zeigen() {
    if (kannTeilen) for (const k of document.querySelectorAll("[data-teilen]")) k.hidden = false;
  }
  zeigen();
  document.addEventListener("htmx:afterSettle", zeigen);

  function adresse(bereich) {
    if (bereich.tagName !== "FORM") return bereich.querySelector("[data-laden]").href;
    return `${bereich.action}?${new URLSearchParams(new FormData(bereich))}`;
  }

  // Das zuletzt geholte PDF bleibt liegen: `laeuft` ist das Versprechen, `datei` das Ergebnis
  let letztes = { url: "", laeuft: null, datei: null };
  function holen(url) {
    if (letztes.url === url && letztes.laeuft) return letztes;
    const dieses = { url, laeuft: null, datei: null };
    dieses.laeuft = (async () => {
      const r = await fetch(url);
      if (!r.ok || !r.headers.get("content-type")?.startsWith(TYP)) throw new Error(r.status);
      const name = r.headers.get("content-disposition")?.match(/filename\*=UTF-8''([^;]+)/)?.[1];
      dieses.datei = new File([await r.blob()], name ? decodeURIComponent(name) : "Rezept.pdf", { type: TYP });
      return dieses.datei;
    })();
    dieses.laeuft.catch(() => { if (letztes === dieses) letztes = { url: "", laeuft: null, datei: null }; });
    letztes = dieses;
    return dieses;
  }

  async function teilen(bereich) {
    const stand = bereich.querySelector("[data-stand]"), auftrag = holen(adresse(bereich));
    try {
      if (!auftrag.datei) {
        stand.textContent = "Das PDF entsteht …";
        await auftrag.laeuft;
      }
    } catch {
      stand.textContent = "Das PDF ließ sich nicht erzeugen. Bitte Auswahl und Verbindung prüfen.";
      return;
    }
    stand.textContent = "";
    try {
      await navigator.share({ files: [auftrag.datei] });
    } catch (f) {
      // Hat das PDF zu lange gebraucht, zählt der Tipp für iOS nicht mehr. Beim nächsten liegt es da.
      if (f.name === "NotAllowedError") stand.textContent = "Das PDF ist fertig. Bitte noch einmal antippen.";
      else if (f.name !== "AbortError") stand.textContent = "Das Teilen hat nicht geklappt.";
    }
  }

  function drucken(url) {
    document.querySelector(".druckrahmen")?.remove();
    const rahmen = document.createElement("iframe");
    rahmen.className = "druckrahmen";
    rahmen.title = "Druckansicht";
    rahmen.addEventListener("load", () => {
      try {
        rahmen.contentWindow.focus();
        rahmen.contentWindow.print();
      } catch { open(url, "_blank", "noopener"); }
    });
    rahmen.src = url;
    document.body.append(rahmen);
  }

  const knopf = (e) => e.target.closest?.("[data-teilen], [data-laden], [data-drucken]");
  // Schon beim Berühren anfangen, dann liegt das PDF beim Loslassen meist bereit
  document.addEventListener("pointerdown", (e) => {
    const k = knopf(e);
    if (k && (k.matches("[data-teilen]") || nurTeilen)) holen(adresse(k.closest("[data-weitergeben]")));
  });
  document.addEventListener("click", (e) => {
    const k = knopf(e);
    if (!k) return;
    const bereich = k.closest("[data-weitergeben]");
    if (k.matches("[data-teilen]") || nurTeilen) {
      e.preventDefault();
      teilen(bereich);
    } else if (k.matches("[data-drucken]") && !finger && navigator.pdfViewerEnabled) {
      e.preventDefault();
      const url = new URL(adresse(bereich));
      url.searchParams.set("zeigen", "1");
      drucken(url.href);
    }
  });
})();
