"""Operacje modułu ryczałt. Składa je ze zbiorczych plików `operacje_<temat>.py`, bez skanowania katalogu."""

from __future__ import annotations

from eliczydlo.moduly.ryczalt.operacje_ewidencja import OPERACJE_EWIDENCJI, OperacjaEwidencji
from eliczydlo.moduly.ryczalt.operacje_odliczenia import OPERACJE_ODLICZENIA, OperacjaOdliczen
from eliczydlo.moduly.ryczalt.operacje_poprawki import (
    OPERACJE_POPRAWKI,
    OperacjaNabywcy,
    OperacjaPoprawy,
    OperacjaZmniejszenia,
)
from eliczydlo.moduly.ryczalt.operacje_sankcja import OPERACJE_SANKCJA, OperacjaSankcji
from eliczydlo.moduly.ryczalt.operacje_zagranica import OPERACJE_ZAGRANICA, OperacjaZagranicy

OPERACJE: tuple[
    OperacjaOdliczen
    | OperacjaEwidencji
    | OperacjaZagranicy
    | OperacjaPoprawy
    | OperacjaZmniejszenia
    | OperacjaNabywcy
    | OperacjaSankcji,
    ...,
] = (
    *OPERACJE_ODLICZENIA,
    *OPERACJE_EWIDENCJI,
    *OPERACJE_ZAGRANICA,
    *OPERACJE_POPRAWKI,
    *OPERACJE_SANKCJA,
)
