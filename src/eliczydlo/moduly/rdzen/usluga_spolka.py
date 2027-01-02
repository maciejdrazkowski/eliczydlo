"""Usługa spółki z o.o.: czy czynność dotyczy spółki z o.o. w danym dniu. Wspólna dla zawiązania i pozostałych kroków spółki."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.reguly_zawiazanie import W_ZOO
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.wybor import Dostepnosc, Stan


def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    return W_ZOO.dostepnosc(k.firma.na_dzien(dzien), dzien)


def spolka_zoo_dzis(k: Kontekst) -> bool:
    # Pozycja menu nie ma dnia, więc patrzy na dzień zegara. Firma bez cech na ten dzień nie jest spółką z o.o.
    try:
        return dostepnosc(k, k.zegar.dzis()).stan is Stan.LICZY
    except Odmowa:
        return False
