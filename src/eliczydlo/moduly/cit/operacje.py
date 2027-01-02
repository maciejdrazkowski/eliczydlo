"""Operacje modułu cit: składa `OPERACJE` z plików tematycznych, rejestr czyta tylko ten plik."""

from __future__ import annotations

from eliczydlo.moduly.cit.operacje_amortyzacja import OPERACJE_AMORTYZACJA, OperacjaAmortyzacja
from eliczydlo.moduly.cit.operacje_budynki import OPERACJE_BUDYNKI, OperacjaBudynki
from eliczydlo.moduly.cit.operacje_darowizny import OPERACJE_DAROWIZN, OperacjaDarowizny
from eliczydlo.moduly.cit.operacje_dokumentacja_tp import OPERACJE_DOKUMENTACJI_TP, OperacjaDokumentacjiTp
from eliczydlo.moduly.cit.operacje_pozyczki import OPERACJE_POZYCZKI, OperacjaPozyczki
from eliczydlo.moduly.cit.operacje_rok import OPERACJE_ROK, OperacjaRok
from eliczydlo.moduly.cit.operacje_roznice import OPERACJE_ROZNICE, OperacjaRoznice
from eliczydlo.moduly.cit.operacje_zrodlo import OPERACJE_ZRODLA, OperacjaZrodla
from eliczydlo.moduly.cit.operacje_samochody import OPERACJE_SAMOCHOD, OperacjaSamochod
from eliczydlo.moduly.cit.operacje_stawka import OPERACJE_STAWKA, OperacjaStawka
from eliczydlo.moduly.cit.operacje_uproszczenia_tp import OPERACJE as OPERACJE_UPROSZCZEN_TP
from eliczydlo.moduly.cit.operacje_uproszczenia_tp import OperacjaUproszczen

OPERACJE: tuple[
    OperacjaPozyczki
    | OperacjaUproszczen
    | OperacjaRok
    | OperacjaStawka
    | OperacjaAmortyzacja
    | OperacjaRoznice
    | OperacjaSamochod
    | OperacjaDokumentacjiTp
    | OperacjaBudynki
    | OperacjaZrodla
    | OperacjaDarowizny,
    ...,
] = (
    *OPERACJE_POZYCZKI,
    *OPERACJE_AMORTYZACJA,
    *OPERACJE_UPROSZCZEN_TP,
    *OPERACJE_ROK,
    *OPERACJE_STAWKA,
    *OPERACJE_ROZNICE,
    *OPERACJE_SAMOCHOD,
    *OPERACJE_DOKUMENTACJI_TP,
    *OPERACJE_BUDYNKI,
    *OPERACJE_ZRODLA,
    *OPERACJE_DAROWIZN,
)
