"""Stawka zastępcza, wolny zawód i zwolnienia z art. 10 ryczałtu: przykłady T, Q i Z z N02-1-3.

Oczekiwane wartości są przepisane z opisu kroku, a nie policzone funkcją testowaną. Przepisy są z `wczytaj()`,
więc stawki i kody z `przepisy/dane/ryczalt.toml` są sprawdzane tam, gdzie leżą.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_zastepcza import DaneZastepcza, DaneZawodu, DaneZwolnieniaArt10
from eliczydlo.moduly.ryczalt.reguly_zastepcza import STAWKA_ZASTEPCZA, WOLNY_ZAWOD, ZWOLNIENIE_ART10
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.CZYNNY)

KONIEC_2026 = date(2026, 12, 31)
POCZATEK_2027 = date(2027, 1, 1)
STYCZEN_2025 = date(2025, 1, 31)
CZERWIEC_2026 = date(2026, 6, 15)
KONIEC_PAZDZIERNIKA_2024 = date(2024, 10, 31)
POCZATEK_LISTOPADA_2024 = date(2024, 11, 1)
STYCZEN_2025_ZWOLNIENIE = date(2025, 1, 15)


def _stawka(punkty: tuple[Punkt, ...], dzien: date, ewidencja: bool | None = True) -> Obliczenie:
    dane = DaneZastepcza(punkty=punkty, ewidencja_dla_kazdego_rodzaju=ewidencja)
    return policz(STAWKA_ZASTEPCZA, dane, cechy=JDG_RYCZALT, na_dzien=dzien, przepisy=PRZEPISY)


def _zawod(zawod: str, zatrudnia: bool | None) -> Obliczenie:
    dane = DaneZawodu(zawod=zawod, zatrudnia_do_istoty_zawodu=zatrudnia)
    return policz(WOLNY_ZAWOD, dane, cechy=JDG_RYCZALT, na_dzien=STYCZEN_2025, przepisy=PRZEPISY)


def _zwolnienie(kod: str, przychod: str, dzien: date) -> Obliczenie:
    dane = DaneZwolnieniaArt10(kod=kod, przychod=Decimal(przychod))
    return policz(ZWOLNIENIE_ART10, dane, cechy=JDG_RYCZALT, na_dzien=dzien, przepisy=PRZEPISY)


# T1 do T13: punkty, dzień, stawka z przykładu i czy przepis daje kilka stawek, czyli są różne kody.
@pytest.mark.parametrize(
    ("punkty", "dzien", "stawka", "kilka"),
    [
        ((Punkt.P5, Punkt.P7), KONIEC_2026, "0.085", False),  # T1
        ((Punkt.P4, Punkt.P5), KONIEC_2026, "0.125", True),  # T2 do 31.12.2026
        ((Punkt.P4, Punkt.P5), POCZATEK_2027, "0.15", True),  # T2 od 1.01.2027
        ((Punkt.P2, Punkt.P5), KONIEC_2026, "0.15", True),  # T3, w opisie bez dnia
        ((Punkt.P1, Punkt.P2), KONIEC_2026, "0.17", True),  # T4, w opisie bez dnia
        ((Punkt.P2, Punkt.P4), KONIEC_2026, "0.15", True),  # T5 do 31.12.2026
        ((Punkt.P2, Punkt.P4), POCZATEK_2027, "0.15", True),  # T5 od 1.01.2027
        ((Punkt.P1B, Punkt.P5), date(2027, 6, 15), "0.17", True),  # T6
        ((Punkt.P2A, Punkt.P5), KONIEC_2026, "0.14", True),  # T7
        ((Punkt.P2B, Punkt.P5), KONIEC_2026, "0.12", True),  # T7
        ((Punkt.P3, Punkt.P5), KONIEC_2026, "0.10", True),  # T7
        ((Punkt.P5, Punkt.ZBYCIE_PRAW), KONIEC_2026, "0.085", False),  # T10
        ((Punkt.P5, Punkt.P6), KONIEC_2026, "0.085", False),  # T11 do 31.12.2026
        ((Punkt.P5, Punkt.P6), POCZATEK_2027, "0.085", False),  # T11 od 1.01.2027
        ((Punkt.P1, Punkt.P2, Punkt.P2A, Punkt.P2B, Punkt.P3), KONIEC_2026, "0.17", True),  # T12 do 31.12.2026
        ((Punkt.P1, Punkt.P2, Punkt.P2A, Punkt.P2B, Punkt.P3), POCZATEK_2027, "0.17", True),  # T12 od 1.01.2027
        ((Punkt.P5, Punkt.P7), STYCZEN_2025, "0.085", False),  # T13
    ],
)
def test_t_stawka_zastepcza_z_tabeli(
    punkty: tuple[Punkt, ...], dzien: date, stawka: str, kilka: bool
) -> None:
    obliczenie = _stawka(punkty, dzien)
    assert obliczenie.kwota("stawka").wartosc == Decimal(stawka)
    assert obliczenie.ustalenie("kilka_stawek").wartosc == kilka


def test_t8_jeden_punkt_odmawia_kodem_jedna_stawka() -> None:
    with pytest.raises(Odmowa) as blad:
        _stawka((Punkt.P5,), KONIEC_2026)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.jedna_stawka", "punkty")


def test_e1_brak_odpowiedzi_o_ewidencje_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _stawka((Punkt.P5, Punkt.P7), KONIEC_2026, None)
    assert (blad.value.kod, blad.value.pole) == (
        "ryczalt.brak_odpowiedzi_ewidencja",
        "ewidencja_dla_kazdego_rodzaju",
    )


def test_e2_bez_ewidencji_stawka_8_5_procent() -> None:
    # Art. 12 ust. 3: bez ewidencji pozwalającej ustalić przychody każdego rodzaju stawka to 8,5 % bez podziału na punkty.
    obliczenie = _stawka((Punkt.P2, Punkt.P4), KONIEC_2026, False)
    assert obliczenie.kwota("stawka").wartosc == Decimal("0.085")
    assert obliczenie.ustalenie("bez_ewidencji").wartosc is True


def test_t9_punkt8_odmawia_kodem_poza_ewidencja() -> None:
    with pytest.raises(Odmowa) as blad:
        _stawka((Punkt.P8, Punkt.P5), KONIEC_2026)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.punkt8_poza_ewidencja", "punkty")


def test_q1_tlumacz_bez_zatrudnienia_jest_wolnym_zawodem() -> None:
    assert _zawod("tlumacz", False).ustalenie("wolny_zawod").wartosc is True


def test_q2_tlumacz_z_zatrudnieniem_nie_jest_wolnym_zawodem() -> None:
    assert _zawod("tlumacz", True).ustalenie("wolny_zawod").wartosc is False


def test_q3_brak_odpowiedzi_o_zatrudnienie_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _zawod("tlumacz", None)
    assert (blad.value.kod, blad.value.pole) == (
        "ryczalt.brak_odpowiedzi_zatrudnienie",
        "zatrudnia_do_istoty_zawodu",
    )


def test_q4_zawod_spoza_listy_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _zawod("fryzjer", False)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.zawod_spoza_listy", "zawod")


# Q5: każdy z pozostałych 15 kodów z listy, bez zatrudniania, daje wolny zawód.
@pytest.mark.parametrize(
    "zawod",
    [
        "adwokat",
        "notariusz",
        "radca_prawny",
        "biegly_rewident",
        "ksiegowy",
        "agent_ubezpieczeniowy",
        "agent_ubezpieczen_uzupelniajacych",
        "broker_reasekuracyjny",
        "broker_ubezpieczeniowy",
        "doradca_podatkowy",
        "doradca_restrukturyzacyjny",
        "makler",
        "doradca_inwestycyjny",
        "agent_firmy_inwestycyjnej",
        "rzecznik_patentowy",
    ],
)
def test_q5_pozostale_zawody_z_listy_sa_wolne(zawod: str) -> None:
    assert _zawod(zawod, False).ustalenie("wolny_zawod").wartosc is True


def test_z1_kod_129_zwalnia_cala_kwote() -> None:
    assert _zwolnienie("129", "1000", CZERWIEC_2026).kwota("zwolniony").wartosc == Decimal("1000")


def test_z2_kod_spoza_art10_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _zwolnienie("148", "100", CZERWIEC_2026)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.zwolnienie_spoza_art10", "kod")


@pytest.mark.parametrize("kod", ["152", "153", "154"])
def test_z3_kody_152_do_154_odmawiaja_do_limitu(kod: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _zwolnienie(kod, "100", CZERWIEC_2026)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.zwolnienie_do_limitu", "kod")


def test_z4_kod_160_przed_1_11_2024_jest_spoza_art10() -> None:
    with pytest.raises(Odmowa) as blad:
        _zwolnienie("160", "100", KONIEC_PAZDZIERNIKA_2024)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.zwolnienie_spoza_art10", "kod")


def test_z4_kod_160_od_1_11_2024_zwalnia_cala_kwote() -> None:
    obliczenie = _zwolnienie("160", "100", POCZATEK_LISTOPADA_2024)
    assert obliczenie.kwota("zwolniony").wartosc == Decimal("100")
    assert obliczenie.kwota("przychod").wartosc == Decimal("100")


def test_z5_kod_160_w_2025_zwalnia_500() -> None:
    assert _zwolnienie("160", "500", STYCZEN_2025_ZWOLNIENIE).kwota("zwolniony").wartosc == Decimal("500")


def test_z6_przychod_zero_odmawia_kwota_niedodatnia() -> None:
    with pytest.raises(Odmowa) as blad:
        _zwolnienie("129", "0", CZERWIEC_2026)
    assert (blad.value.kod, blad.value.pole) == ("ryczalt.kwota_niedodatnia", "przychod")


# Z7: każdy z pozostałych 21 kodów z art. 10 po 1.11.2024 (bez 29 i 129) zwalnia 100.
@pytest.mark.parametrize(
    "kod",
    [
        "28a",
        "29aa",
        "29b",
        "43",
        "46",
        "46c",
        "47a",
        "71a",
        "102a",
        "111",
        "114",
        "121",
        "121a",
        "122",
        "125",
        "125a",
        "131a",
        "136",
        "137",
        "155",
        "160",
    ],
)
def test_z7_pozostale_kody_art10_zwalniaja_cala_kwote(kod: str) -> None:
    assert _zwolnienie(kod, "100", CZERWIEC_2026).kwota("zwolniony").wartosc == Decimal("100")


def test_z8_kod_29_zwalnia_przed_i_po_1_11_2024() -> None:
    assert _zwolnienie("29", "100", KONIEC_PAZDZIERNIKA_2024).kwota("zwolniony").wartosc == Decimal("100")
    assert _zwolnienie("29", "100", POCZATEK_LISTOPADA_2024).kwota("zwolniony").wartosc == Decimal("100")
