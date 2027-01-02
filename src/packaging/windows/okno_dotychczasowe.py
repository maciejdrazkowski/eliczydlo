"""Punkt wejścia dotychczasowego okna (Qt), bez konsoli: `eliczydlo-okno-dotychczasowe.exe`,
odpowiednik `pythonw -m eliczydlo.gui`. Budowany z `eliczydlo.spec`.

Wybór programu (`eliczydlo-okno.exe`) uruchamia ten plik dla firm, które jeszcze pracują na starym pliku."""

from __future__ import annotations

import sys

from eliczydlo.gui import logowanie

# Log i `excepthook` przed importem aplikacji: jej moduły ciągną domenę i Qt.
logowanie.zainstaluj_wczesnie()

from eliczydlo.gui.aplikacja import uruchom  # noqa: E402 — po logu i hooku celowo

if __name__ == "__main__":
    sys.exit(uruchom())
