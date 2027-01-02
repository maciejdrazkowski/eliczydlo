"""Składka zdrowotna z danych roku dla doradcy. Niczego nie czyta z bazy poza przepisami i nie zapisuje."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.zus.dane_zdrowotna import DaneKwotowe, DaneRokuWspolnika, DaneRoczneDochodowe, DaneRoczneRyczaltu
from eliczydlo.moduly.zus.reguly_zdrowotna import ZDROWOTNA_KWOTOWA
from eliczydlo.moduly.zus.reguly_zdrowotna_rok import ZDROWOTNA_ROK, ZDROWOTNA_ROK_RYCZALT, ZDROWOTNA_WSPOLNIKA_ROKU
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

# Wspólnik spółki z o.o. płaci składkę za każdy miesiąc osobno, więc roczną składkę składa się z dwunastu miesięcy tej formy.
_SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)


def zdrowotna_od_danych(
    k: Kontekst,
    d: DaneRoczneDochodowe | DaneRoczneRyczaltu | DaneKwotowe,
    *,
    cechy: Cechy,
    dzien: date,
) -> Obliczenie:
    # Doradca podaje cechy sam, więc wynik nie zależy od tego, jaka firma jest zapisana w bazie.
    match d:
        case DaneRoczneDochodowe():
            return policz(ZDROWOTNA_ROK, d, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
        case DaneRoczneRyczaltu():
            return policz(ZDROWOTNA_ROK_RYCZALT, d, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
        case DaneKwotowe():
            return policz(ZDROWOTNA_KWOTOWA, d, cechy=cechy, na_dzien=dzien, przepisy=k.przepisy)
        case _:
            assert_never(d)


def zdrowotna_wspolnika_roku(k: Kontekst, rok: int) -> Obliczenie:
    miesiace = tuple(
        zdrowotna_od_danych(
            k,
            DaneKwotowe(Okres.miesiac(rok, miesiac), False, ""),
            cechy=_SPOLKA_ZOO,
            dzien=date(rok, miesiac, 1),
        )
        for miesiac in range(1, 13)
    )
    return policz(
        ZDROWOTNA_WSPOLNIKA_ROKU,
        DaneRokuWspolnika(miesiace),
        cechy=_SPOLKA_ZOO,
        na_dzien=date(rok, 12, 31),
        przepisy=k.przepisy,
    )
