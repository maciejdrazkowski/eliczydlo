"""Punkt wejścia pliku wykonywalnego okna (bez konsoli), odpowiednik
`pythonw -m eliczydlo.gui`. Budowany z `eliczydlo.spec`."""

from __future__ import annotations

import sys

from eliczydlo.gui.aplikacja import uruchom

if __name__ == "__main__":
    sys.exit(uruchom())
