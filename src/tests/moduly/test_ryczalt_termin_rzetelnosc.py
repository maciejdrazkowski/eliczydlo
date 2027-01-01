"""Termin wpisu przychodu i rzetelność ewidencji ryczałtu: przykłady D1 do D4 i G1 do G4 z opisu kroku N02-1-6.

Wartości oczekiwane są przepisane z opisu kroku. Dane czyta czytelnik z przepisy/dane/ryczalt.toml.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane_przychod import DaneRzetelnosci, DaneTerminuWpisu
from eliczydlo.moduly.ryczalt.reguly_przychod import RZETELNOSC, TERMIN_WPISU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
WPIS_W_TERMINIE = "w_terminie"
TERMIN_EWIDENCJI = "ryczalt.wpis_ewidencji"

EWIDENCJA = Cechy(
    forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY
)
# Wspólne wiersze wzoru C z opisu: KPiR, księga rachunkowa i spółka cywilna z ewidencją.
KPIR_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
SPOLKA_ZOO_CIT = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.ZWOLNIONY
)
SPOLKA_CYWILNA_EWIDENCJA = Cechy(
    forma=Forma.SPOLKA_CYWILNA,
    ksiega=Ksiega.EWIDENCJA_RYCZALTU,
    opodatkowanie=Opodatkowanie.U_WSPOLNIKOW,
    vat=StatusVat.ZWOLNIONY,
)


def _termin(uzyskano: date, wpisano: date, cechy: Cechy = EWIDENCJA) -> Obliczenie:
    dane = DaneTerminuWpisu(data_uzyskania=uzyskano, data_wpisu=wpisano)
    return policz(TERMIN_WPISU, dane, cechy=cechy, na_dzien=uzyskano, przepisy=PRZEPISY)


def _rzetelnosc(dzien: date, bledne: str, ewidencja: str, cechy: Cechy = EWIDENCJA) -> Obliczenie:
    dane = DaneRzetelnosci(bledne_wpisy=Decimal(bledne), przychod_ewidencji=Decimal(ewidencja))
    return policz(RZETELNOSC, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


# D1: przychód 15.01.2027 r., termin 20.02.2027 r. to sobota, więc przechodzi na poniedziałek 22.02.2027 r.
@pytest.mark.parametrize(
    ("wpis", "oczekiwany"),
    [(date(2027, 2, 21), True), (date(2027, 2, 22), True), (date(2027, 2, 23), False)],
)
def test_d1_termin_w_sobote_przechodzi_na_poniedzialek(wpis: date, oczekiwany: bool) -> None:
    obliczenie = _termin(date(2027, 1, 15), wpis)
    assert obliczenie.ustalenie(TERMIN_EWIDENCJI).wartosc == date(2027, 2, 22)
    assert obliczenie.ustalenie(WPIS_W_TERMINIE).wartosc is oczekiwany
    # Termin nie ma kwoty, więc wynik jest bez kwot.
    assert obliczenie.wyniki == ()


# D2: przychód z 31.12.2025 r. ma termin 20.01.2026 r., a przychód z 1.01.2026 r. ma termin 20.02.2026 r.
def test_d2_przychod_z_konca_2025_ma_termin_w_2026_a_wpis_20_01_jest_w_terminie() -> None:
    obliczenie = _termin(date(2025, 12, 31), date(2026, 1, 20))
    assert obliczenie.ustalenie(TERMIN_EWIDENCJI).wartosc == date(2026, 1, 20)
    assert obliczenie.ustalenie(WPIS_W_TERMINIE).wartosc is True


def test_d2_przychod_z_1_01_2026_ma_termin_20_02_2026() -> None:
    obliczenie = _termin(date(2026, 1, 1), date(2026, 1, 20))
    assert obliczenie.ustalenie(TERMIN_EWIDENCJI).wartosc == date(2026, 2, 20)
    assert obliczenie.ustalenie(WPIS_W_TERMINIE).wartosc is True


# D3: przychód 15.01.2025 r., wpis 20.02.2025 r. jest w terminie, bo termin wypada w czwartek.
def test_d3_wpis_20_02_2025_jest_w_terminie() -> None:
    obliczenie = _termin(date(2025, 1, 15), date(2025, 2, 20))
    assert obliczenie.ustalenie(TERMIN_EWIDENCJI).wartosc == date(2025, 2, 20)
    assert obliczenie.ustalenie(WPIS_W_TERMINIE).wartosc is True


# D4: przychód 15.12.2024 r., termin 20.01.2025 r., a wpis 21.01.2025 r. jest już po terminie.
def test_d4_wpis_21_01_2025_jest_po_terminie() -> None:
    obliczenie = _termin(date(2024, 12, 15), date(2025, 1, 21))
    assert obliczenie.ustalenie(TERMIN_EWIDENCJI).wartosc == date(2025, 1, 20)
    assert obliczenie.ustalenie(WPIS_W_TERMINIE).wartosc is False


# G1: rok 2026, ewidencja 200 000 zł, granica 0,5 % to 1 000 zł. Błędy do granicy włącznie mieszczą się.
@pytest.mark.parametrize(
    ("bledne", "oczekiwany"),
    [("999", True), ("1000", True), ("1001", False)],
)
def test_g1_bledy_do_granicy_wlacznie_mieszcza_sie(bledne: str, oczekiwany: bool) -> None:
    obliczenie = _rzetelnosc(date(2026, 12, 31), bledne, "200000")
    assert obliczenie.kwota("granica").wartosc == Decimal("1000")
    assert obliczenie.ustalenie("miesci_sie").wartosc is oczekiwany


# G2: granica 1 000 zł w obu latach, bo tolerancja 0,5 % obowiązuje przed 2026 r. i od 2026 r.
@pytest.mark.parametrize("dzien", [date(2025, 12, 31), date(2026, 12, 31)])
def test_g2_tolerancja_jest_ta_sama_w_2025_i_2026(dzien: date) -> None:
    obliczenie = _rzetelnosc(dzien, "1000", "200000")
    assert obliczenie.kwota("granica").wartosc == Decimal("1000")
    assert obliczenie.ustalenie("miesci_sie").wartosc is True


# G3: ujemne błędy to odmowa z kodem kwoty ujemnej, a nie wynik.
def test_g3_ujemne_bledy_sa_odmowa() -> None:
    with pytest.raises(Odmowa) as blad:
        _rzetelnosc(date(2026, 12, 31), "-1", "200000")
    assert blad.value.kod == "ryczalt.kwota_ujemna"


# G4: ewidencja 0 zł i błędy 0 zł: granica 0 zł, a zero mieści się w zerze.
def test_g4_zero_ewidencji_i_zero_bledow_mieszcza_sie_w_granicy_zero() -> None:
    obliczenie = _rzetelnosc(date(2026, 12, 31), "0", "0")
    assert obliczenie.kwota("granica").wartosc == Decimal("0")
    assert obliczenie.ustalenie("miesci_sie").wartosc is True


# Wspólne wiersze wzoru C: firma spoza ewidencji dostaje odmowę z kodem innej księgi, a spółka z ewidencją liczy.
@pytest.mark.parametrize("cechy", [KPIR_SKALA, SPOLKA_ZOO_CIT])
def test_wzor_c_odmawia_firmie_bez_ewidencji_ryczaltu(cechy: Cechy) -> None:
    with pytest.raises(Odmowa) as blad:
        _termin(date(2027, 1, 15), date(2027, 2, 22), cechy)
    assert blad.value.kod == "ryczalt.inna_ksiega"
    with pytest.raises(Odmowa) as blad_rzetelnosci:
        _rzetelnosc(date(2026, 12, 31), "999", "200000", cechy)
    assert blad_rzetelnosci.value.kod == "ryczalt.inna_ksiega"


def test_wzor_c_spolka_cywilna_z_ewidencja_liczy_termin() -> None:
    obliczenie = _termin(date(2027, 1, 15), date(2027, 2, 22), SPOLKA_CYWILNA_EWIDENCJA)
    assert obliczenie.ustalenie(WPIS_W_TERMINIE).wartosc is True
