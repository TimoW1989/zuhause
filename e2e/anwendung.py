"""App für die Browsertests: Alles außerhalb kommt aus Attrappen, nie aus dem Netz."""

from app.main import create_app as _create_app
from tests.attrappen import Attrappen


def create_app():
    return _create_app(transport=Attrappen())
