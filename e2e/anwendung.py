"""App für die Browsertests: Alles außerhalb kommt aus Attrappen, nie aus dem Netz."""

import sys
from pathlib import Path

from app.main import create_app as _create_app
from tests.attrappen import Attrappen

sys.path.append(str(Path(__file__).parent.parent / "tests"))  # für den Baustein „beispiel“


def create_app():
    attrappen = Attrappen()
    attrappen.modell_dauer = 1.5  # damit der Zustand „entsteht gerade“ zu sehen ist
    return _create_app(transport=attrappen)
