"""Usługi momentu obowiązku i adnotacji na fakturze: dobór wiersza po dniu i wywołanie reguły."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.vat.dane import DaneAdnotacji, DaneMomentu
from eliczydlo.moduly.vat.reguly_moment import WYBOR_ADNOTACJE, WYBOR_MOMENT, brak_dnia_wykonania, zaliczka_przed_wykonaniem
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie


def moment(k: Kontekst, polecenie: DaneMomentu) -> Obliczenie:
    # Zaliczka przed wykonaniem wybiera wiersz tabeli swoim dniem, a pozostałe sprzedaże dniem wykonania.
    zaliczka = zaliczka_przed_wykonaniem(polecenie)
    if zaliczka is not None:
        dzien = zaliczka[1]
    elif polecenie.wykonanie is not None:
        dzien = polecenie.wykonanie
    else:
        raise brak_dnia_wykonania()
    return policz(
        WYBOR_MOMENT,
        polecenie,
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def adnotacje(k: Kontekst, polecenie: DaneAdnotacji, dzien_faktury: date) -> Obliczenie:
    return policz(
        WYBOR_ADNOTACJE,
        polecenie,
        cechy=k.firma.na_dzien(dzien_faktury),
        na_dzien=dzien_faktury,
        przepisy=k.przepisy,
    )
