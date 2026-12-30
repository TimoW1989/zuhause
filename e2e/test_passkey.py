"""Anmelden ohne Passwort im echten Browser, mit einem eingebauten Prüfgerät statt Face ID."""

import re

import pytest

from e2e.test_groessen import GROESSEN, PASSWORT, browser, pruefen, server, zustand  # noqa: F401


@pytest.mark.parametrize(("groesse", "schema"), [("handy", "light"), ("pc", "dark")])
def test_einrichten_und_anmelden(browser, server, zustand, groesse, schema):  # noqa: F811
    # Eine IP-Adresse geht dafür nicht, es braucht einen Namen
    adresse = server[0].replace("127.0.0.1", "localhost")
    breite, hoehe = GROESSEN[groesse]
    kontext = browser.new_context(
        base_url=adresse, viewport={"width": breite, "height": hoehe}, color_scheme=schema
    )
    s, fehler = kontext.new_page(), []
    s.set_default_timeout(8000)
    s.on("console", lambda m: fehler.append(m.text) if m.type == "error" else None)
    cdp = kontext.new_cdp_session(s)
    cdp.send("WebAuthn.enable")
    wahl = {"protocol": "ctap2", "transport": "internal", "hasResidentKey": True}
    wahl |= {"hasUserVerification": True, "isUserVerified": True}
    geraet = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": wahl})["authenticatorId"]

    def erkannt(ja):
        daten = {"authenticatorId": geraet, "isUserVerified": ja}
        cdp.send("WebAuthn.setUserVerified", daten)

    s.goto("/login")
    s.get_by_label("Name").fill("Alex")
    s.get_by_label("Passwort").fill(PASSWORT)
    s.get_by_role("button", name="Anmelden", exact=True).click()
    s.wait_for_url(adresse + "/")
    s.goto("/einstellungen/zugang")
    s.get_by_text("Gerät einrichten").first.click()
    feld = s.get_by_label("Dein Passwort zur Sicherheit")
    einrichten = s.get_by_role("button", name=re.compile("einrichten$"))
    feld.fill("falsch")
    einrichten.click()
    s.get_by_text("Das Passwort ist falsch.").wait_for()
    feld.fill(PASSWORT)
    pruefen(s, groesse, schema, "passkey-einrichten")
    einrichten.click()
    s.get_by_text("Beim nächsten Mal geht das Anmelden ohne Passwort.").wait_for()
    pruefen(s, groesse, schema, "passkey-eingerichtet")

    s.get_by_role("button", name="Abmelden").click()
    s.wait_for_url("**/login")
    s.goto("/login?weiter=/haushalt")
    pruefen(s, groesse, schema, "passkey-login")
    knopf = s.get_by_role("button", name=re.compile("Face ID"))
    erkannt(False)
    knopf.click()
    s.get_by_text("Abgebrochen oder nicht erkannt.").wait_for()
    erkannt(True)
    knopf.click()
    s.get_by_role("heading", name="Haushalt", level=1).wait_for()

    s.goto("/einstellungen/zugang")
    s.locator("summary", has_text="Entfernen").first.click()
    s.get_by_role("button", name="Jetzt entfernen").first.click()
    s.get_by_text("Alle anderen Geräte sind abgemeldet.").wait_for()
    assert [f for f in fehler if "422" not in f] == []
    kontext.close()
