"""Punkt wejścia `eliczydlo-okno.exe` (bez konsoli): wybór programu i, dla `--ramka`, ramka okna.

Wybór uruchamia dotychczasowe okno z `eliczydlo-okno-dotychczasowe.exe` obok siebie, a ramkę
w tym samym pliku wykonywalnym. Budowany z `eliczydlo.spec`."""

from __future__ import annotations

from eliczydlo.okno.wybor import wejscie

wejscie()
