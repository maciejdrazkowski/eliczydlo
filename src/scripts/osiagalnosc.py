"""Wypisuje operacje rejestru programu, które nie mają drogi ze strony albo wymagają ekranu bez niego.

Uruchomienie z katalogu `src/`: `python3 -B scripts/osiagalnosc.py`. Wynik to wiersze `klucz<TAB>stan`,
gdzie stan to `bez_drogi_w_rejestrze` albo `bez_ekranu`. Rejestr nie widzi dróg spoza niego (start, okno), więc
sa na tej liście razem z operacjami bez drogi. Jawna lista to `BEZ_DROGI` i `DROGA_POZA_REJESTREM` w
`tests/operacje/test_osiagalnosc_ekranow.py`, a test sprawdza, że wynik równa się ich sumie.
"""

from __future__ import annotations

import sys

from eliczydlo.operacje.rejestr import REJESTR
from eliczydlo.strona import menu
from eliczydlo.strona.ekrany import EKRANY


def main(argv: list[str]) -> int:
    del argv
    for klucz in menu.nieosiagalne(REJESTR, EKRANY):
        print(f"{klucz}\tbez_drogi_w_rejestrze")
    for klucz in menu.bez_ekranu(REJESTR):
        print(f"{klucz}\tbez_ekranu")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
