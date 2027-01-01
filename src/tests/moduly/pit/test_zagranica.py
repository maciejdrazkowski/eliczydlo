"""Podatek od dochodów z zagranicy: wartości z ręcznego rachunku, progi odliczenia i odmowy."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit.dane_zagranica import DanePodatkuZagranicy, PodatekZagraniczny
from eliczydlo.moduly.pit.reguly_zagranica import PODATEK_Z_ZAGRANICY
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie

DZIEN = date(2026, 12, 31)


def _cechy(forma: Forma, ksiega: Ksiega, opodatkowanie: Opodatkowanie) -> Cechy:
    return Cechy(forma=forma, ksiega=ksiega, opodatkowanie=opodatkowanie, vat=StatusVat.CZYNNY)


SKALA = _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA)
LINIOWY = _cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.LINIOWY)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _kraj(kraj: str, dochod: str, podatek: str) -> PodatekZagraniczny:
    return PodatekZagraniczny(kraj=kraj, dochod=Decimal(dochod), podatek=Decimal(podatek))


def _policz(
    przepisy: Przepisy,
    cechy: Cechy,
    *,
    podstawa: str,
    laczny: str,
    zwolniony: str = "0",
    na_polowe: bool = False,
    kraje: tuple[PodatekZagraniczny, ...] = (),
) -> Obliczenie:
    d = DanePodatkuZagranicy(
        podstawa=Decimal(podstawa),
        na_polowe=na_polowe,
        dochod_laczny=Decimal(laczny),
        dochod_zwolniony=Decimal(zwolniony),
        kraje=kraje,
    )
    return policz(PODATEK_Z_ZAGRANICY, d, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


# Na liniowym odliczenie z kraju nie przekracza części podatku przypadającej na dochód z tego kraju.
@pytest.mark.parametrize(
    ("podatek_za_granica", "odliczenie", "po_odliczeniu"),
    [
        ("5000", "5000", "14000"),
        ("7599.99", "7599.99", "11400.01"),
        ("7600", "7600", "11400"),
        ("7600.01", "7600", "11400"),
    ],
)
def test_liniowy_podatek_obliczony_19_procent_i_limit_kraju(
    przepisy: Przepisy, podatek_za_granica: str, odliczenie: str, po_odliczeniu: str
) -> None:
    wynik = _policz(
        przepisy, LINIOWY, podstawa="100000", laczny="100000", kraje=(_kraj("DE", "40000", podatek_za_granica),)
    )
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("19000")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal(odliczenie)
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal(po_odliczeniu)


# Limit liczy się osobno dla każdego kraju, a nie dla sumy krajów.
def test_dwa_kraje_limit_liczy_sie_dla_kazdego_osobno(przepisy: Przepisy) -> None:
    wynik = _policz(
        przepisy,
        LINIOWY,
        podstawa="100000",
        laczny="100000",
        kraje=(_kraj("DE", "40000", "9000"), _kraj("FR", "20000", "1000")),
    )
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("19000")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("8600")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("10400")


# Dochód zwolniony tylko podnosi stopę, a podatek liczy się od podstawy bez niego.
def test_skala_dochod_zwolniony_daje_stope_bez_odliczenia(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="60000", laczny="60000", zwolniony="60000")
    assert wynik.kwota("stopa").wartosc == Decimal("0.09")
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("5400")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("0")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("5400")


# Na skali limit to część podatku przypadająca na dochód z zagranicy, a nie cały podatek z kraju.
def test_skala_limit_z_udzialu_dochodu_w_laczny(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="150000", laczny="150000", kraje=(_kraj("DE", "30000", "5000"),))
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("20400")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("4080")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("16320")


# Gdy cały dochód pochodzi z zagranicy, limit jest całym podatkiem, więc nic nie zostaje.
def test_caly_dochod_z_zagranicy_zjada_caly_podatek(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="50000", laczny="50000", kraje=(_kraj("DE", "50000", "3000"),))
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("2400")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("2400")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("0")


# Przy wspólnym rozliczeniu podstawę i dochód zwolniony dzieli się na pół, a wynik mnoży z powrotem.
def test_skala_na_polowe_dzieli_podstawe_i_mnozy_wynik(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="160000", laczny="160000", zwolniony="80000", na_polowe=True)
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("14400")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("0")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("14400")


# Bez zagranicy skala liczy zwykły podatek, a lista krajów jest pusta.
def test_skala_bez_zagranicy_liczy_zwykly_podatek(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="100000", laczny="100000")
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("8400")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("0")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("8400")


# Kraj z większym dochodem niż łączny odmawia z polem `kraje`, zanim cokolwiek się policzy.
def test_dochody_krajow_ponad_laczny_odmawiaja(przepisy: Przepisy) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, SKALA, podstawa="10000", laczny="10000", kraje=(_kraj("DE", "10000.01", "1000"),))
    assert blad.value.kod == "pit.zagranica_ponad_dochod"
    assert blad.value.pole == "kraje"


# Same zera dają zera i nie ma dzielenia przez dochód łączny, bo nie ma krajów.
def test_same_zera_daja_zera(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="0", laczny="0")
    assert wynik.kwota("podatek_obliczony").wartosc == Decimal("0")
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("0")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("0")


# Gdy dochód łączny wynosi zero, a kraj też nie ma dochodu, limit wynosi zero zamiast dzielenia przez zero.
def test_dochod_laczny_zero_daje_zero_limitu(przepisy: Przepisy) -> None:
    wynik = _policz(przepisy, SKALA, podstawa="0", laczny="0", kraje=(_kraj("DE", "0", "1000"),))
    assert wynik.kwota("odliczenie_zagraniczne").wartosc == Decimal("0")
    assert wynik.kwota("podatek_po_odliczeniu").wartosc == Decimal("0")


# Dochód zwolniony dotyczy tylko skali, więc na liniowym wywołanie z nim jest błędem wołającego.
def test_liniowy_z_dochodem_zwolnionym_to_blad(przepisy: Przepisy) -> None:
    with pytest.raises(ValueError):
        _policz(przepisy, LINIOWY, podstawa="100000", laczny="100000", zwolniony="1")


# Formy bez podatku od dochodu odmawiają kodem wiersza, który je wybrał, zamiast liczyć odliczenie.
@pytest.mark.parametrize(
    ("cechy", "kod"),
    [
        (_cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT), "pit.przy_ryczalcie"),
        (_cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW), "pit.licz_dla_wspolnika"),
        (_cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT), "pit.podatnik_nie_osoba"),
    ],
)
def test_formy_bez_podatku_od_dochodu_odmawiaja(przepisy: Przepisy, cechy: Cechy, kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _policz(przepisy, cechy, podstawa="120000", laczny="120000")
    assert blad.value.kod == kod
