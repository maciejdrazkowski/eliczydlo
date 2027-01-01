"""Usługa kosztu wydatku: odpowiada, czy wydatek jest kosztem. Nic nie zapisuje, więc ekran zakupów woła ją tak samo."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_wydatki import DaneWydatku, PytanieWydatku, SprawdzWydatek, WynikWydatku
from eliczydlo.moduly.pit.reguly_wydatki import WYLACZENIE_KOSZTU
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Dostepnosc


def rozstrzygnij_wydatek(k: Kontekst, p: PytanieWydatku) -> Obliczenie:
    return policz(
        WYLACZENIE_KOSZTU,
        p.wydatek,
        cechy=k.firma.na_dzien(p.dzien),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )


def dostepnosc(k: Kontekst, dzien: date) -> Dostepnosc:
    # Dostępność liczy ta sama tabela co wynik, więc ekran nie pokaże operacji, której program nie policzy.
    return WYLACZENIE_KOSZTU.dostepnosc(k.firma.na_dzien(dzien), dzien)


def sprawdz_wydatek(k: Kontekst, p: SprawdzWydatek) -> WynikWydatku:
    obliczenie = rozstrzygnij_wydatek(
        k,
        PytanieWydatku(
            dzien=p.dzien,
            wydatek=DaneWydatku(
                rodzaj=p.rodzaj,
                kwota=p.kwota,
                inwestycja_trwa=p.inwestycja_trwa,
                ubytek_zwolniony_z_akcyzy=p.ubytek_zwolniony_z_akcyzy,
            ),
        ),
    )
    jest = obliczenie.ustalenie("jest_kosztem")
    podstawy = ", ".join(podstawa.jednostka for podstawa in jest.przepisy)
    return WynikWydatku(
        zdanie=f"{jest.opis} Podstawa: {podstawy}.",
        koszt=obliczenie.kwota("koszt").wartosc,
    )
