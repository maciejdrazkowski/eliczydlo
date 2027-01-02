"""Usługa kosztu wydatku: odpowiada, czy wydatek jest kosztem. Nic nie zapisuje, więc ekran zakupów woła ją tak samo."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_wydatki import (
    DaneNabytejWierzytelnosci,
    DaneWydatku,
    PytanieWierzytelnosci,
    PytanieWydatku,
    SprawdzWierzytelnosc,
    SprawdzWydatek,
    WynikWierzytelnosci,
    WynikWydatku,
)
from eliczydlo.moduly.pit.reguly_wydatki import WIERZYTELNOSC_NABYTA, WYLACZENIE_KOSZTU
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.kwoty import Jednostka, wartosc_tekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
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


def rozlicz_wierzytelnosc(k: Kontekst, p: PytanieWierzytelnosci) -> Obliczenie:
    # Okres rozliczeniowy kończy się dniem, w którym liczy się stan prawny i cechy firmy.
    return policz(
        WIERZYTELNOSC_NABYTA,
        p.wierzytelnosc,
        cechy=k.firma.na_dzien(p.okres.do),
        na_dzien=p.okres.do,
        przepisy=k.przepisy,
    )


def dostepnosc_wierzytelnosci(k: Kontekst, dzien: date) -> Dostepnosc:
    return WIERZYTELNOSC_NABYTA.dostepnosc(k.firma.na_dzien(dzien), dzien)


def sprawdz_wierzytelnosc(k: Kontekst, p: SprawdzWierzytelnosc) -> WynikWierzytelnosci:
    obliczenie = rozlicz_wierzytelnosc(
        k,
        PytanieWierzytelnosci(
            okres=Okres(p.okres_od, p.okres_do),
            wierzytelnosc=DaneNabytejWierzytelnosci(
                nabycie=p.nabycie,
                liczba=p.liczba,
                cena=p.cena,
                przychod_okresu=p.przychod_okresu,
                oplaty_i_odsetki=p.oplaty_i_odsetki,
                potracone_wczesniej=p.potracone_wczesniej,
            ),
        ),
    )
    koszt = obliczenie.kwota("koszt").wartosc
    dochod = obliczenie.kwota("dochod").wartosc
    poza = obliczenie.kwota("poza_rozliczeniem").wartosc
    return WynikWierzytelnosci(
        zdanie=(
            f"Koszt {wartosc_tekst(koszt, Jednostka.ZL)}, dochód {wartosc_tekst(dochod, Jednostka.ZL)}, "
            f"opłaty i odsetki poza rozliczeniem {wartosc_tekst(poza, Jednostka.ZL)}."
        ),
        koszt=koszt,
        dochod=dochod,
        poza_rozliczeniem=poza,
    )
