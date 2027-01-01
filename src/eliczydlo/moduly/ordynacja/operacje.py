"""Operacje ordynacji podatkowej: składa `OPERACJE` z plików tematycznych, rejestr czyta tylko ten plik."""

from __future__ import annotations

from typing import Never

from eliczydlo.moduly.ordynacja.dane_termin_zaplaty import SprawdzTerminZaplaty, WynikTerminuZaplaty
from eliczydlo.moduly.ordynacja.operacje_naleznosci import OPERACJE_NALEZNOSCI, OperacjaNaleznosci
from eliczydlo.moduly.ordynacja.operacje_odsetki import OPERACJE_ODSETKI, OperacjaOdsetki
from eliczydlo.moduly.ordynacja.operacje_postepowania import OPERACJE as OPERACJE_POSTEPOWANIA
from eliczydlo.moduly.ordynacja.operacje_postepowania import OperacjaPostepowania
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OPERACJE as OPERACJE_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.operacje_sprawozdanie import OperacjaSprawozdania
from eliczydlo.moduly.ordynacja.operacje_termin_zaplaty import OPERACJE as OPERACJE_TERMIN_ZAPLATY
from eliczydlo.moduly.ordynacja.operacje_zaliczenie import OPERACJE_ZALICZENIA, OperacjaFormyZaplaty, OperacjaZaliczenia
from eliczydlo.moduly.ordynacja.operacje_terminy import OPERACJE as OPERACJE_TERMINOW
from eliczydlo.moduly.ordynacja.operacje_terminy import OperacjaTerminow
from eliczydlo.operacje.deklaracja import Operacja

OPERACJE: tuple[
    OperacjaPostepowania
    | OperacjaOdsetki
    | OperacjaNaleznosci
    | OperacjaSprawozdania
    | OperacjaTerminow
    | Operacja[SprawdzTerminZaplaty, WynikTerminuZaplaty, Never, Never]
    | OperacjaZaliczenia
    | OperacjaFormyZaplaty,
    ...,
] = (
    *OPERACJE_POSTEPOWANIA,
    *OPERACJE_ODSETKI,
    *OPERACJE_NALEZNOSCI,
    *OPERACJE_SPRAWOZDANIA,
    *OPERACJE_TERMINOW,
    *OPERACJE_TERMIN_ZAPLATY,
    *OPERACJE_ZALICZENIA,
)
