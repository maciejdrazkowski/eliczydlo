"""Usługa dnia przychodu PIT: odpowiada, kiedy powstaje przychód z art. 14. Nic nie zapisuje, więc ekran może ją wołać tak samo."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_data_przychodu import DanePrzychodu
from eliczydlo.moduly.pit.reguly_data_przychodu import DATA_PRZYCHODU, dzien_przychodu
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc


def ustal_przychod(k: Kontekst, dane: DanePrzychodu) -> Obliczenie:
    # Dzień bierze ta sama funkcja, która wybiera wiersz tabeli, więc dzień i wynik nie mogą się rozjechać.
    dzien = dzien_przychodu(dane)
    return policz(DATA_PRZYCHODU, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    # Dostępność liczy ta sama tabela co wynik, więc ekran nie pokaże wyboru, którego program nie policzy.
    return DATA_PRZYCHODU.dostepnosc(k.firma.na_dzien(dzien), dzien)
