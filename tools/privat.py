"""Sucht Privates im Repo: Heimnetz-Adressen, E-Mail-Adressen und eigene Wörter.

Geprüft werden alle eingecheckten Dateien und die ganze Commit-Geschichte (Angaben und Texte).
Eigene Wörter (Namen, Domain, Ort) stehen je Zeile in .privat-woerter. Die Datei bleibt lokal;
auf GitHub laufen deshalb nur die allgemeinen Muster. Treffer nennen nur den Ort, nicht den Inhalt,
damit der Fund nicht im öffentlichen Protokoll landet.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
IPV4 = re.compile(
    r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])"
)
MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", re.IGNORECASE)
MAIL_ERLAUBT = re.compile(
    r"noreply@(?:anthropic|github)\.com|.+@users\.noreply\.github\.com|.+@(?:.+\.)?example(?:\..+)?",
    re.IGNORECASE,
)


def funde(text: str, woerter: list[str]) -> list[str]:
    arten = []
    if IPV4.search(text):
        arten.append("Adresse aus dem Heimnetz")
    if any(not MAIL_ERLAUBT.fullmatch(m) for m in MAIL.findall(text)):
        arten.append("E-Mail-Adresse")
    if any(re.search(rf"(?<!\w){re.escape(w)}", text, re.IGNORECASE) for w in woerter):
        arten.append("eigenes Wort")
    return arten


def git(*args: str) -> str:
    lauf = subprocess.run(["git", *args], cwd=WURZEL, capture_output=True, check=True)
    return lauf.stdout.decode("utf-8", "replace")


def main() -> int:
    liste = WURZEL / ".privat-woerter"
    zeilen = liste.read_text(encoding="utf-8").splitlines() if liste.exists() else []
    woerter = [z.strip() for z in zeilen if z.strip()]
    treffer = []
    for name in filter(None, git("ls-files", "-z").split("\0")):
        treffer += [f"{name}: {a} (Dateiname)" for a in funde(name, woerter)]
        inhalt = (WURZEL / name).read_bytes()
        if b"\0" in inhalt:
            continue
        for nr, zeile in enumerate(inhalt.decode("utf-8", "replace").splitlines(), 1):
            treffer += [f"{name}:{nr}: {a}" for a in funde(zeile, woerter)]
    if git("rev-list", "--all", "--max-count=1").strip():
        for eintrag in git("log", "HEAD", "--format=%h%x1f%an%n%ae%n%cn%n%ce%n%B%x1e").split(
            "\x1e"
        ):
            kennung, _, text = eintrag.strip().partition("\x1f")
            treffer += [f"Commit {kennung}: {a}" for a in funde(text, woerter)]
        # Auch, was in früheren Commits stand und später gelöscht wurde
        for kennung in git("rev-list", "HEAD").split():
            neu = "\n".join(
                z[1:]
                for z in git("show", "--format=", "--unified=0", kennung).splitlines()
                if z.startswith("+") and not z.startswith("+++")
            )
            treffer += [f"Inhalt von Commit {kennung[:8]}: {a}" for a in funde(neu, woerter)]
    print("\n".join(treffer) or f"Nichts Privates gefunden ({len(woerter)} eigene Wörter geprüft).")
    return 1 if treffer else 0


if __name__ == "__main__":
    sys.exit(main())
