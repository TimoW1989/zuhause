// Anmelden und Einrichten mit Face ID, Fingerabdruck oder Windows Hello. Ohne Unterstützung oder
// ohne HTTPS bleibt alles ausgeblendet, das Passwort geht immer.
(() => {
  if (!window.PublicKeyCredential || !navigator.credentials) return;
  const roh = (t) => {
    const s = atob(t.replaceAll("-", "+").replaceAll("_", "/"));
    return Uint8Array.from(s, (z) => z.charCodeAt(0));
  };
  const text = (b) =>
    btoa(String.fromCharCode(...new Uint8Array(b)))
      .replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
  const liste = (l) => (l || []).map((x) => ({ ...x, id: roh(x.id) }));

  async function schicken(adresse, daten) {
    const r = await fetch(adresse, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(daten),
    });
    if (r.redirected) {  // inzwischen abgemeldet
      location.assign("/login");
      return new Promise(() => {});
    }
    const a = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(a.fehler || "Das hat nicht geklappt. Bitte noch einmal versuchen.");
    return a;
  }

  async function einrichten(form) {
    const o = await schicken(form.dataset.anfang, { passwort: form.elements.passwort.value });
    const c = await navigator.credentials.create({
      publicKey: {
        ...o,
        challenge: roh(o.challenge),
        user: { ...o.user, id: roh(o.user.id) },
        excludeCredentials: liste(o.excludeCredentials),
      },
    });
    return {
      antwort: {
        id: c.id, rawId: text(c.rawId), type: c.type,
        response: {
          clientDataJSON: text(c.response.clientDataJSON),
          attestationObject: text(c.response.attestationObject),
        },
      },
    };
  }

  async function anmelden(form) {
    const o = await schicken(form.dataset.anfang, {});
    const c = await navigator.credentials.get({
      publicKey: { ...o, challenge: roh(o.challenge), allowCredentials: liste(o.allowCredentials) },
    });
    const nutzer = c.response.userHandle;
    return {
      weiter: form.dataset.weiter,
      antwort: {
        id: c.id, rawId: text(c.rawId), type: c.type,
        response: {
          clientDataJSON: text(c.response.clientDataJSON),
          authenticatorData: text(c.response.authenticatorData),
          signature: text(c.response.signature),
          userHandle: nutzer ? text(nutzer) : null,
        },
      },
    };
  }

  const warum = (e) => {
    if (e.name === "NotAllowedError") return "Abgebrochen oder nicht erkannt. Bitte noch einmal versuchen.";
    if (e.name === "InvalidStateError") return "Dieses Gerät ist schon eingerichtet.";
    return e instanceof DOMException ? "Das kann dieses Gerät gerade nicht." : e.message;
  };

  for (const form of document.querySelectorAll("form[data-passkey]")) {
    form.closest("[data-nur-passkey]").hidden = false;
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const knopf = form.querySelector("button"), meldung = form.querySelector("[role=alert]");
      knopf.disabled = true;
      meldung.hidden = true;
      try {
        const daten = await (form.dataset.passkey === "neu" ? einrichten : anmelden)(form);
        location.assign((await schicken(form.dataset.ziel, daten)).ziel);
      } catch (f) {
        meldung.textContent = warum(f);
        meldung.hidden = false;
        knopf.disabled = false;
      }
    });
  }
})();
