"""Punkt wejścia pliku wykonywalnego okna (bez konsoli), odpowiednik
`pythonw -m eliczydlo.gui`. Budowany z `eliczydlo.spec`."""

from __future__ import annotations

import sys

from eliczydlo.gui import logowanie

# Log i `excepthook` przed importem aplikacji: jej moduły ciągną domenę i Qt.
logowanie.zainstaluj_wczesnie()

from eliczydlo.gui.aplikacja import uruchom  # noqa: E402 — po logu i hooku celowo

if __name__ == "__main__":
    sys.exit(uruchom())
