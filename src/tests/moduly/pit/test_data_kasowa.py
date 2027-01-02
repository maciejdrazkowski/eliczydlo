"""Daty przy metodzie kasowej PIT (N01-3-3): dzień przychodu i dzień kosztu.

Wartości oczekiwane wpisano ręcznie z opisu kroku i z rachunku dat, nie liczy ich testowana funkcja.
Dane są fikcyjne.
"""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_kasowa import DaneKosztuKasowego, DanePrzychoduKasowego
from eliczydlo.moduly.pit.reguly_kasowa import (
    KOD_LIKWIDACJA,
    KOD_UDZIAL,
    KOSZT_KASOWY,
    PRZYCHOD_KASOWY,
)
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

PRZEPISY = wczytaj()

JDG_KPIR = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
JDG_RYCZALT = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.CZYNNY
)
JDG_KSIEGI = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.CZYNNY
)
DZIEN = date(2026, 6, 15)


def _przychod(
    *,
    zaplata: date | None = None,
    likwidacja: date | None = None,
    nabywca: bool = True,
    w_terminie: bool = True,
    udzial: Decimal | None = None,
    szkodliwy: bool = False,
    trwaly: bool = False,
) -> DanePrzychoduKasowego:
    return DanePrzychoduKasowego(
        data_zaplaty=zaplata,
        data_likwidacji=likwidacja,
        nabywca_przedsiebiorca=nabywca,
        faktura_w_terminie=w_terminie,
        udzial_powiazanego=udzial,
        kraj_szkodliwej_konkurencji=szkodliwy,
        srodek_trwaly=trwaly,
    )


def _koszt(
    *,
    zaplata: date | None = None,
    sprzedawca: bool = True,
    amortyzacja: bool = False,
    koniec: date | None = None,
) -> DaneKosztuKasowego:
    return DaneKosztuKasowego(
        data_zaplaty=zaplata,
        sprzedawca_przedsiebiorca=sprzedawca,
        amortyzacja=amortyzacja,
        koniec_ostatniego_okresu=koniec,
    )


def _licz_przychod(dane: DanePrzychoduKasowego, faktura: date, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    return policz(PRZYCHOD_KASOWY, dane, cechy=cechy, na_dzien=faktura, przepisy=PRZEPISY)


def _licz_koszt(dane: DaneKosztuKasowego, poniesienie: date) -> Obliczenie:
    return policz(KOSZT_KASOWY, dane, cechy=JDG_KPIR, na_dzien=poniesienie, przepisy=PRZEPISY)


def _odmowa_przychod(dane: DanePrzychoduKasowego, faktura: date) -> Odmowa:
    with pytest.raises(Odmowa) as blad:
        _licz_przychod(dane, faktura)
    return blad.value


# Dzień wystawienia faktury 10.03.2026: przychód najpóźniej 10.03.2028, bo dwa lata z pit.kasowa_lata.
FAKTURA = date(2026, 3, 10)
NAJPOZNIEJ = date(2028, 3, 10)


def test_pola_danych_przychodu_maja_kolejnosc_z_opisu() -> None:
    assert [pole.name for pole in dataclasses.fields(DanePrzychoduKasowego)] == [
        "data_zaplaty",
        "data_likwidacji",
        "nabywca_przedsiebiorca",
        "faktura_w_terminie",
        "udzial_powiazanego",
        "kraj_szkodliwej_konkurencji",
        "srodek_trwaly",
    ]


def test_pola_danych_kosztu_maja_kolejnosc_z_opisu() -> None:
    assert [pole.name for pole in dataclasses.fields(DaneKosztuKasowego)] == [
        "data_zaplaty",
        "sprzedawca_przedsiebiorca",
        "amortyzacja",
        "koniec_ostatniego_okresu",
    ]


# Przychód, krok 4a: bez zapłaty i likwidacji dzień przychodu to najpóźniejszy dzień z dwóch lat.
def test_przychod_bez_zaplaty_to_najpozniejszy_dzien() -> None:
    wynik = _licz_przychod(_przychod(), FAKTURA)
    assert wynik.ustalenie("najpozniej").wartosc == NAJPOZNIEJ
    assert wynik.ustalenie("data").wartosc == NAJPOZNIEJ


def test_przychod_zaplata_w_dwoch_latach_wyznacza_dzien() -> None:
    wynik = _licz_przychod(_przychod(zaplata=date(2027, 11, 5)), FAKTURA)
    assert wynik.ustalenie("zaplata_przed_granica").wartosc is True
    assert wynik.ustalenie("data").wartosc == date(2027, 11, 5)


def test_przychod_zaplata_po_dwoch_latach_nie_wyznacza_dnia() -> None:
    wynik = _licz_przychod(_przychod(zaplata=date(2028, 3, 11)), FAKTURA)
    assert wynik.ustalenie("zaplata_przed_granica").wartosc is False
    assert wynik.ustalenie("data").wartosc == NAJPOZNIEJ


def test_przychod_zaplata_w_dniu_granicy_wyznacza_dzien() -> None:
    wynik = _licz_przychod(_przychod(zaplata=NAJPOZNIEJ), FAKTURA)
    assert wynik.ustalenie("data").wartosc == NAJPOZNIEJ


def test_przychod_likwidacja_przed_dniem_wyznacza_dzien() -> None:
    wynik = _licz_przychod(_przychod(zaplata=date(2026, 9, 1), likwidacja=date(2026, 6, 30)), FAKTURA)
    assert wynik.ustalenie("likwidacja_przed_data").wartosc is True
    assert wynik.ustalenie("data").wartosc == date(2026, 6, 30)


def test_przychod_likwidacja_w_dniu_faktury_jest_dopuszczalna() -> None:
    wynik = _licz_przychod(_przychod(likwidacja=FAKTURA), FAKTURA)
    assert wynik.ustalenie("data").wartosc == FAKTURA


def test_przychod_likwidacja_przed_faktura_odmawia() -> None:
    blad = _odmowa_przychod(_przychod(likwidacja=date(2026, 3, 9)), FAKTURA)
    assert blad.kod == KOD_LIKWIDACJA
    assert blad.pole == "data_likwidacji"
    assert blad.komunikat == "Likwidacja nie może być wcześniejsza niż faktura."
    assert blad.co_dalej == "Popraw datę likwidacji albo faktury."


def test_przychod_udzial_poza_zakresem_odmawia() -> None:
    blad = _odmowa_przychod(_przychod(udzial=Decimal("1.5")), FAKTURA)
    assert blad.kod == KOD_UDZIAL
    assert blad.pole == "udzial_powiazanego"
    assert blad.komunikat == "Udział musi być od 0 % do 100 %."
    assert blad.co_dalej == "Popraw udział."


# Próg 5 % z pit.kasowa_powiazany_udzial: udział od progu w górę wyłącza metodę kasową.
def test_przychod_udzial_od_progu_wylacza_metode() -> None:
    wynik = _licz_przychod(_przychod(udzial=Decimal("0.05")), FAKTURA)
    assert wynik.ustalenie("powiazanie_wylacza").wartosc is True
    assert wynik.ustalenie("ma_zastosowanie").wartosc is False


def test_przychod_udzial_ponizej_progu_nie_wylacza_metody() -> None:
    wynik = _licz_przychod(_przychod(udzial=Decimal("0.04")), FAKTURA)
    assert wynik.ustalenie("powiazanie_wylacza").wartosc is False
    assert wynik.ustalenie("ma_zastosowanie").wartosc is True
    assert wynik.ustalenie("data").wartosc == NAJPOZNIEJ


@pytest.mark.parametrize(
    "dane",
    [
        pytest.param(_przychod(nabywca=False), id="nabywca_nie_przedsiebiorca"),
        pytest.param(_przychod(w_terminie=False), id="faktura_poza_terminem"),
        pytest.param(_przychod(szkodliwy=True), id="kraj_szkodliwej_konkurencji"),
        pytest.param(_przychod(trwaly=True), id="srodek_trwaly"),
    ],
)
def test_przychod_wylaczenie_oddaje_dzien_wywolujacemu(dane: DanePrzychoduKasowego) -> None:
    wynik = _licz_przychod(dane, FAKTURA)
    assert wynik.ustalenie("ma_zastosowanie").wartosc is False


def test_przychod_dostepnosc_ksiegi_rachunkowe_odmawia_kasowej() -> None:
    dostepnosc = PRZYCHOD_KASOWY.dostepnosc(JDG_KSIEGI, DZIEN)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "pit.kasowa_ksiegi"


def test_przychod_dostepnosc_ryczalt_liczy() -> None:
    assert PRZYCHOD_KASOWY.dostepnosc(JDG_RYCZALT, DZIEN).stan is Stan.LICZY


# Koszt, krok 4b: bez zapłaty koszt nie jest do odliczenia.
def test_koszt_bez_zaplaty_nie_jest_potracalny() -> None:
    wynik = _licz_koszt(_koszt(), date(2026, 5, 10))
    assert wynik.ustalenie("potracalny").wartosc is False


def test_koszt_zaplata_przed_poniesieniem_daje_dzien_poniesienia() -> None:
    wynik = _licz_koszt(_koszt(zaplata=date(2026, 5, 1)), date(2026, 5, 10))
    assert wynik.ustalenie("zaplata_po_poniesieniu").wartosc is False
    assert wynik.ustalenie("potracalny").wartosc is True
    assert wynik.ustalenie("data").wartosc == date(2026, 5, 10)


def test_koszt_zaplata_po_poniesieniu_daje_dzien_zaplaty() -> None:
    wynik = _licz_koszt(_koszt(zaplata=date(2026, 7, 1)), date(2026, 5, 10))
    assert wynik.ustalenie("zaplata_po_poniesieniu").wartosc is True
    assert wynik.ustalenie("data").wartosc == date(2026, 7, 1)


def test_koszt_zaplata_po_koncu_okresu_daje_koniec_okresu() -> None:
    wynik = _licz_koszt(_koszt(zaplata=date(2026, 7, 1), koniec=date(2026, 6, 30)), date(2026, 5, 10))
    assert wynik.ustalenie("zaplata_po_ostatnim_okresie").wartosc is True
    assert wynik.ustalenie("data").wartosc == date(2026, 6, 30)


def test_koszt_zaplata_w_okresie_zostaje_dniem_zaplaty() -> None:
    wynik = _licz_koszt(_koszt(zaplata=date(2026, 6, 20), koniec=date(2026, 6, 30)), date(2026, 5, 10))
    assert wynik.ustalenie("zaplata_po_ostatnim_okresie").wartosc is False
    assert wynik.ustalenie("data").wartosc == date(2026, 6, 20)


@pytest.mark.parametrize(
    "dane",
    [
        pytest.param(_koszt(zaplata=date(2026, 7, 1), amortyzacja=True), id="amortyzacja"),
        pytest.param(_koszt(zaplata=date(2026, 7, 1), sprzedawca=False), id="sprzedawca_nie_przedsiebiorca"),
    ],
)
def test_koszt_wylaczenie_oddaje_dzien_wywolujacemu(dane: DaneKosztuKasowego) -> None:
    wynik = _licz_koszt(dane, date(2026, 5, 10))
    assert wynik.ustalenie("ma_zastosowanie").wartosc is False


def test_koszt_dostepnosc_ryczalt_odmawia_bez_kosztow() -> None:
    dostepnosc = KOSZT_KASOWY.dostepnosc(JDG_RYCZALT, DZIEN)
    assert dostepnosc.stan is Stan.NIE_DOTYCZY
    assert dostepnosc.odmowa is not None
    assert dostepnosc.odmowa.kod == "pit.ryczalt_bez_kosztow"


def test_koszt_dostepnosc_ksiegi_rachunkowe_liczy_dzien_kosztu() -> None:
    assert KOSZT_KASOWY.dostepnosc(JDG_KPIR, DZIEN).stan is Stan.LICZY
