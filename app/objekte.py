"""Lohnende Ziele für kleine Teleskope, von Mitteleuropa aus sichtbar.

Koordinaten J2000 in Grad (SIMBAD), bei Gruppen die Mitte. Größe in Bogenminuten.
"""

from __future__ import annotations

from dataclasses import dataclass

ARTEN = {"galaxie": "Galaxie", "nebel": "Nebel", "haufen": "Sternhaufen"}


@dataclass(frozen=True)
class Objekt:
    kennung: str
    name: str
    art: str
    ra: float
    dek: float
    gross: float
    klein: float
    reiz: int  # 1 bis 5: wie viel schon eine Stunde Belichtung zeigt

    @property
    def adresse(self) -> str:
        """Für die Adresse der Seite: „NGC 891“ wird zu „ngc-891“."""
        return self.kennung.lower().replace(" ", "-")


OBJEKTE = (
    Objekt("M31", "Andromedagalaxie", "galaxie", 10.68, 41.27, 178, 63, 5),
    Objekt("M33", "Dreiecksgalaxie", "galaxie", 23.46, 30.66, 70, 41, 3),
    Objekt("M81", "Bodes Galaxie und Zigarre", "galaxie", 148.93, 69.37, 45, 30, 4),
    Objekt("M101", "Feuerradgalaxie", "galaxie", 210.8, 54.35, 28, 27, 3),
    Objekt("M51", "Whirlpoolgalaxie", "galaxie", 202.47, 47.2, 11, 9, 4),
    Objekt("M63", "Sonnenblumengalaxie", "galaxie", 198.96, 42.03, 12, 7, 2),
    Objekt("M64", "Galaxie mit dem schwarzen Auge", "galaxie", 194.18, 21.68, 10, 5, 1),
    Objekt("M65", "Leo-Triplett", "galaxie", 169.9, 13.15, 40, 35, 3),
    Objekt("M106", "Galaxie M106", "galaxie", 184.74, 47.3, 19, 7, 2),
    Objekt("NGC 4565", "Nadelgalaxie", "galaxie", 189.09, 25.99, 16, 2, 2),
    Objekt("NGC 4631", "Walgalaxie", "galaxie", 190.53, 32.54, 15, 3, 2),
    Objekt("NGC 891", "Galaxie NGC 891", "galaxie", 35.64, 42.35, 13, 3, 2),
    Objekt("NGC 2903", "Galaxie NGC 2903", "galaxie", 143.04, 21.5, 12, 6, 2),
    Objekt("NGC 7331", "Galaxie NGC 7331", "galaxie", 339.27, 34.42, 11, 4, 2),
    Objekt("NGC 6946", "Feuerwerksgalaxie", "galaxie", 308.72, 60.15, 11, 10, 2),
    Objekt("M42", "Orionnebel", "nebel", 83.82, -5.39, 65, 40, 5),
    Objekt("IC 434", "Pferdekopfnebel", "nebel", 85.25, -2.5, 60, 40, 4),
    Objekt("M78", "Reflexionsnebel M78", "nebel", 86.69, 0.08, 8, 6, 2),
    Objekt("M1", "Krebsnebel", "nebel", 83.63, 22.02, 7, 5, 3),
    Objekt("NGC 2237", "Rosettennebel", "nebel", 97.65, 4.98, 80, 60, 4),
    Objekt("NGC 2264", "Konusnebel", "nebel", 100.22, 9.88, 60, 30, 2),
    Objekt("NGC 2174", "Affenkopfnebel", "nebel", 92.42, 20.5, 40, 30, 3),
    Objekt("IC 443", "Quallennebel", "nebel", 94.25, 22.57, 50, 40, 3),
    Objekt("IC 405", "Flammensternnebel", "nebel", 79.35, 34.38, 37, 19, 2),
    Objekt("IC 410", "Kaulquappennebel", "nebel", 80.5, 33.48, 40, 30, 2),
    Objekt("NGC 1499", "Kaliforniennebel", "nebel", 60.82, 36.42, 145, 40, 2),
    Objekt("IC 1805", "Herznebel", "nebel", 38.21, 61.47, 100, 80, 3),
    Objekt("IC 1848", "Seelennebel", "nebel", 42.85, 60.42, 100, 60, 3),
    Objekt("NGC 281", "Pacman-Nebel", "nebel", 13.1, 56.56, 35, 30, 3),
    Objekt("NGC 7635", "Blasennebel", "nebel", 350.2, 61.2, 15, 8, 3),
    Objekt("IC 1396", "Elefantenrüsselnebel", "nebel", 324.75, 57.51, 170, 140, 2),
    Objekt("NGC 7000", "Nordamerikanebel", "nebel", 314.7, 44.33, 120, 100, 4),
    Objekt("IC 5070", "Pelikannebel", "nebel", 312.75, 44.37, 60, 50, 3),
    Objekt("NGC 6888", "Sichelnebel", "nebel", 303.03, 38.35, 18, 12, 3),
    Objekt("NGC 6992", "Östlicher Schleiernebel", "nebel", 314.08, 31.74, 60, 20, 4),
    Objekt("NGC 6960", "Westlicher Schleiernebel", "nebel", 311.41, 30.71, 70, 15, 3),
    Objekt("NGC 7023", "Irisnebel", "nebel", 315.4, 68.16, 18, 18, 2),
    Objekt("IC 5146", "Kokonnebel", "nebel", 328.37, 47.25, 12, 12, 2),
    Objekt("M8", "Lagunennebel", "nebel", 270.9, -24.39, 90, 40, 4),
    Objekt("M20", "Trifidnebel", "nebel", 270.68, -22.97, 28, 28, 3),
    Objekt("M16", "Adlernebel", "nebel", 274.69, -13.79, 35, 28, 4),
    Objekt("M17", "Omeganebel", "nebel", 275.2, -16.17, 20, 15, 4),
    Objekt("M27", "Hantelnebel", "nebel", 299.9, 22.72, 8, 6, 4),
    Objekt("M57", "Ringnebel", "nebel", 283.4, 33.03, 2, 1, 3),
    Objekt("M97", "Eulennebel", "nebel", 168.7, 55.02, 3, 3, 1),
    Objekt("M76", "Kleiner Hantelnebel", "nebel", 25.58, 51.58, 3, 2, 1),
    Objekt("NGC 7293", "Helixnebel", "nebel", 337.41, -20.84, 25, 18, 3),
    Objekt("M45", "Plejaden", "haufen", 56.6, 24.11, 110, 90, 4),
    Objekt("M44", "Krippe", "haufen", 130.05, 19.62, 95, 90, 2),
    Objekt("NGC 869", "Doppelhaufen im Perseus", "haufen", 35.1, 57.13, 60, 30, 3),
    Objekt("M35", "Sternhaufen M35", "haufen", 92.27, 24.34, 28, 28, 2),
    Objekt("M37", "Sternhaufen M37", "haufen", 88.07, 32.55, 24, 24, 2),
    Objekt("M46", "Sternhaufen M46", "haufen", 115.44, -14.84, 27, 27, 2),
    Objekt("M52", "Sternhaufen M52", "haufen", 351.19, 61.59, 13, 13, 1),
    Objekt("M11", "Wildentenhaufen", "haufen", 282.77, -6.27, 14, 14, 2),
    Objekt("M3", "Kugelsternhaufen M3", "haufen", 205.55, 28.38, 18, 18, 2),
    Objekt("M5", "Kugelsternhaufen M5", "haufen", 229.64, 2.08, 20, 20, 2),
    Objekt("M13", "Herkuleshaufen", "haufen", 250.42, 36.46, 20, 20, 4),
    Objekt("M92", "Kugelsternhaufen M92", "haufen", 259.28, 43.14, 14, 14, 2),
    Objekt("M15", "Kugelsternhaufen M15", "haufen", 322.49, 12.17, 18, 18, 2),
    Objekt("M2", "Kugelsternhaufen M2", "haufen", 323.36, -0.82, 16, 16, 2),
    Objekt("M22", "Kugelsternhaufen M22", "haufen", 279.1, -23.91, 32, 32, 3),
)
