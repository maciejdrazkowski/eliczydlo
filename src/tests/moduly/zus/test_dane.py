"""Dane przepisów ZUS właściciela: wartości, okna dat i termin wniosku z plików `przepisy/dane`.

Oczekiwane wartości są przepisane z opisu kroku, a nie liczone kodem, który testujemy.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.zus.podstawy import (
    MZP_2026_ART48_PKT1,
    PP_18_1,
    SUS_18_8,
    SUS_18A_1,
    SUS_18A_2_PKT1,
    SUS_18C_1,
    SUS_18C_2,
    SUS_18C_3,
    SUS_18C_4,
    SUS_18C_11A,
    SUS_18C_11_PKT3,
    SUS_18C_11_PKT6,
    SUS_18C_12,
    SUS_20_3,
    SUS_22_1_PKT1,
    SUS_22_1_PKT2,
    SUS_22_1_PKT3,
    SUS_22_1_PKT4,
    SWIADCZENIA_17C_5,
    UZ_79_1,
    WYP_28_1,
    ZASILKOWA_4_1_PKT2,
)
from eliczydlo.przepisy.zbior import ZbiorPrzepisow, wczytaj
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa, Podstawa


@pytest.fixture(scope="module")
def przepisy() -> ZbiorPrzepisow:
    return wczytaj()


def _brak_wartosci(przepisy: ZbiorPrzepisow, klucz: str, dzien: date) -> None:
    with pytest.raises(Odmowa) as blad:
        przepisy.wartosc(klucz, dzien)
    assert blad.value.kod == "przepisy.brak_wartosci"


@pytest.mark.parametrize(
    ("dzien", "prognoza", "limit"),
    [
        (date(2025, 1, 1), Decimal("8673"), Decimal("260190")),
        (date(2026, 1, 1), Decimal("9420"), Decimal("282600")),
        (date(2027, 1, 1), Decimal("10033"), Decimal("300990")),
    ],
)
def test_roczny_limit_podstawy_to_30_krotnosc_prognozy(
    przepisy: ZbiorPrzepisow, dzien: date, prognoza: Decimal, limit: Decimal
) -> None:
    assert przepisy.wartosc("rdzen.prognozowane_wynagrodzenie", dzien).wartosc == prognoza
    assert przepisy.wartosc("rdzen.roczny_limit_podstawy", dzien).wartosc == limit
    assert limit == 30 * prognoza


@pytest.mark.parametrize(
    ("dzien", "kwota"),
    [
        (date(2021, 1, 1), Decimal("2800")),
        (date(2023, 6, 30), Decimal("3490")),
        (date(2023, 7, 1), Decimal("3600")),
        (date(2024, 6, 30), Decimal("4242")),
        (date(2024, 7, 1), Decimal("4300")),
        (date(2025, 1, 1), Decimal("4666")),
        (date(2026, 1, 1), Decimal("4806")),
        (date(2027, 1, 1), Decimal("4950")),
    ],
)
def test_placa_minimalna_od_pierwszego_dnia_okresu(przepisy: ZbiorPrzepisow, dzien: date, kwota: Decimal) -> None:
    assert przepisy.wartosc("rdzen.minimalne_wynagrodzenie", dzien).wartosc == kwota


def test_placa_minimalna_przed_2021_brak_wartosci(przepisy: ZbiorPrzepisow) -> None:
    _brak_wartosci(przepisy, "rdzen.minimalne_wynagrodzenie", date(2020, 12, 31))


def test_na_1_01_2028_brak_wartosci_dla_rocznych_kwot(przepisy: ZbiorPrzepisow) -> None:
    # Kwota roczna bez wartości na kolejny rok to odmowa, nigdy poprzednia wartość.
    dzien = date(2028, 1, 1)
    _brak_wartosci(przepisy, "rdzen.minimalne_wynagrodzenie", dzien)
    _brak_wartosci(przepisy, "rdzen.prognozowane_wynagrodzenie", dzien)
    _brak_wartosci(przepisy, "rdzen.roczny_limit_podstawy", dzien)


def test_wniosek_dziewiecdziesiat_dni_od_1_09_2027(przepisy: ZbiorPrzepisow) -> None:
    termin = przepisy.termin("zus.wniosek_dziewiecdziesiat", date(2027, 9, 1))
    assert termin.dzien == date(2027, 11, 30)
    assert termin.dzien_ustawowy == date(2027, 11, 30)
    assert ZASILKOWA_4_1_PKT2 in termin.podstawy


# Wartości z kluczami, które mają wersję obowiązującą 1.01.2025. Dwa klucze MZP mają wersje
# do 2025 i od 2026, więc ich dostępność sprawdza test osobno.
KLUCZE_OBOWIAZUJACE_1_01_2025 = (
    "rdzen.minimalne_wynagrodzenie",
    "rdzen.prognozowane_wynagrodzenie",
    "rdzen.roczny_limit_podstawy",
    "rdzen.krotnosc_limitu_chorobowej",
    "rdzen.stawka_emerytalna",
    "rdzen.stawka_rentowa",
    "rdzen.stawka_chorobowa",
    "rdzen.wypadkowa_najwyzsza_stopa_grup",
    "rdzen.wypadkowa_udzial_malego_platnika",
    "rdzen.wypadkowa_limit_ubezpieczonych",
    "zus.wypadkowa_stopa_min",
    "zus.wypadkowa_stopa_max",
    "zus.pelna_podstawa_udzial",
    "zus.ulga_na_start_okres",
    "zus.ulga_na_start_przerwa",
    "zus.preferencyjna_okres",
    "zus.preferencyjna_przerwa",
    "zus.preferencyjna_podstawa_udzial",
    "zus.mzp_limit_przychodu",
    "zus.mzp_gorna_udzial",
    "zus.mzp_dolna_udzial",
    "zus.mzp_wspolczynnik",
    "zus.mzp_wspolczynnik_ryczaltu",
    "zus.mzp_dni_wzoru",
    "zus.mzp_minimum_dni",
    "zus.mzp_limit_miesiecy_do_2025",
    "zus.mzp_okres_miesiecy_do_2025",
)


@pytest.mark.parametrize("klucz", KLUCZE_OBOWIAZUJACE_1_01_2025)
def test_wartosc_dostepna_1_01_2025(przepisy: ZbiorPrzepisow, klucz: str) -> None:
    assert przepisy.wartosc(klucz, date(2025, 1, 1)).klucz == klucz


def test_mzp_36_i_60_miesiecy_do_2025_i_od_2026(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.wartosc("zus.mzp_limit_miesiecy_do_2025", date(2025, 1, 1)).wartosc == Decimal("36")
    assert przepisy.wartosc("zus.mzp_okres_miesiecy_do_2025", date(2025, 1, 1)).wartosc == Decimal("60")
    assert przepisy.wartosc("zus.mzp_limit_miesiecy", date(2026, 1, 1)).wartosc == Decimal("36")
    assert przepisy.wartosc("zus.mzp_okres_miesiecy", date(2026, 1, 1)).wartosc == Decimal("60")
    assert MZP_2026_ART48_PKT1 in przepisy.wartosc("zus.mzp_limit_miesiecy", date(2026, 1, 1)).podstawy


def test_zdrowotna_i_swiadczenie_znane_od_stanu_tekstu(przepisy: ZbiorPrzepisow) -> None:
    # Najstarszy przeczytany tekst ma stan 25.09.2025 (zdrowotna) i 5.08.2026 (świadczenie),
    # więc wcześniej program odmawia zamiast zgadywać.
    _brak_wartosci(przepisy, "rdzen.zdrowotna_stawka", date(2025, 1, 1))
    _brak_wartosci(przepisy, "rdzen.swiadczenie_rodzicielskie", date(2025, 1, 1))
    assert przepisy.wartosc("rdzen.zdrowotna_stawka", date(2025, 9, 25)).wartosc == Decimal("0.09")
    assert przepisy.wartosc("rdzen.swiadczenie_rodzicielskie", date(2026, 8, 5)).wartosc == Decimal("1000")


def test_dzien_przed_stanem_tekstu_to_brak_wartosci(przepisy: ZbiorPrzepisow) -> None:
    # Wartość „nie” zaczyna się od stanu tekstu 22.02.2024, a dzień wcześniej nie ma podstawy.
    _brak_wartosci(przepisy, "zus.preferencyjna_okres", date(2024, 2, 21))
    _brak_wartosci(przepisy, "rdzen.krotnosc_limitu_chorobowej", date(2024, 2, 21))


def test_najwyzsza_stopa_wypadkowa_konczy_sie_31_03_2027(przepisy: ZbiorPrzepisow) -> None:
    assert przepisy.wartosc("rdzen.wypadkowa_najwyzsza_stopa_grup", date(2027, 3, 31)).wartosc == Decimal("0.0333")
    _brak_wartosci(przepisy, "rdzen.wypadkowa_najwyzsza_stopa_grup", date(2027, 4, 1))


@pytest.mark.parametrize(
    ("klucz", "dzien", "wartosc", "jednostka", "podstawa"),
    [
        ("rdzen.stawka_emerytalna", date(2026, 6, 1), Decimal("0.1952"), Jednostka.ULAMEK, SUS_22_1_PKT1),
        ("rdzen.stawka_rentowa", date(2026, 6, 1), Decimal("0.08"), Jednostka.ULAMEK, SUS_22_1_PKT2),
        ("rdzen.stawka_chorobowa", date(2026, 6, 1), Decimal("0.0245"), Jednostka.ULAMEK, SUS_22_1_PKT3),
        ("rdzen.krotnosc_limitu_chorobowej", date(2026, 6, 1), Decimal("2.5"), Jednostka.ULAMEK, SUS_20_3),
        ("rdzen.wypadkowa_udzial_malego_platnika", date(2024, 1, 1), Decimal("0.50"), Jednostka.ULAMEK, WYP_28_1),
        ("rdzen.wypadkowa_limit_ubezpieczonych", date(2026, 6, 1), Decimal("9"), Jednostka.SZTUKI, WYP_28_1),
        ("rdzen.wypadkowa_najwyzsza_stopa_grup", date(2026, 6, 1), Decimal("0.0333"), Jednostka.ULAMEK, WYP_28_1),
        ("zus.wypadkowa_stopa_min", date(2026, 6, 1), Decimal("0.0040"), Jednostka.ULAMEK, SUS_22_1_PKT4),
        ("zus.wypadkowa_stopa_max", date(2026, 6, 1), Decimal("0.0812"), Jednostka.ULAMEK, SUS_22_1_PKT4),
        ("zus.pelna_podstawa_udzial", date(2026, 6, 1), Decimal("0.60"), Jednostka.ULAMEK, SUS_18_8),
        ("zus.ulga_na_start_okres", date(2026, 6, 1), Decimal("6"), Jednostka.MIESIACE, PP_18_1),
        ("zus.ulga_na_start_przerwa", date(2026, 6, 1), Decimal("60"), Jednostka.MIESIACE, PP_18_1),
        ("zus.preferencyjna_okres", date(2026, 6, 1), Decimal("24"), Jednostka.MIESIACE, SUS_18A_1),
        ("zus.preferencyjna_przerwa", date(2026, 6, 1), Decimal("60"), Jednostka.MIESIACE, SUS_18A_2_PKT1),
        ("zus.preferencyjna_podstawa_udzial", date(2026, 6, 1), Decimal("0.30"), Jednostka.ULAMEK, SUS_18A_1),
        ("zus.mzp_limit_przychodu", date(2026, 6, 1), Decimal("120000"), Jednostka.ZL, SUS_18C_1),
        ("zus.mzp_gorna_udzial", date(2026, 6, 1), Decimal("0.60"), Jednostka.ULAMEK, SUS_18C_2),
        ("zus.mzp_dolna_udzial", date(2026, 6, 1), Decimal("0.30"), Jednostka.ULAMEK, SUS_18C_2),
        ("zus.mzp_wspolczynnik", date(2026, 6, 1), Decimal("0.5"), Jednostka.ULAMEK, SUS_18C_3),
        ("zus.mzp_wspolczynnik_ryczaltu", date(2026, 6, 1), Decimal("0.5"), Jednostka.ULAMEK, SUS_18C_12),
        ("zus.mzp_dni_wzoru", date(2026, 6, 1), Decimal("30"), Jednostka.DNI, SUS_18C_4),
        ("zus.mzp_minimum_dni", date(2026, 6, 1), Decimal("60"), Jednostka.DNI, SUS_18C_11_PKT3),
        ("zus.mzp_limit_miesiecy", date(2026, 6, 1), Decimal("36"), Jednostka.MIESIACE, SUS_18C_11A),
        ("zus.mzp_okres_miesiecy", date(2026, 6, 1), Decimal("60"), Jednostka.MIESIACE, SUS_18C_11A),
        ("zus.mzp_limit_miesiecy_do_2025", date(2025, 6, 1), Decimal("36"), Jednostka.MIESIACE, SUS_18C_11_PKT6),
        ("zus.mzp_okres_miesiecy_do_2025", date(2025, 6, 1), Decimal("60"), Jednostka.MIESIACE, SUS_18C_11_PKT6),
        ("rdzen.zdrowotna_stawka", date(2025, 9, 25), Decimal("0.09"), Jednostka.ULAMEK, UZ_79_1),
        ("rdzen.swiadczenie_rodzicielskie", date(2026, 8, 5), Decimal("1000"), Jednostka.ZL, SWIADCZENIA_17C_5),
    ],
)
def test_wartosc_z_opisu_kroku(
    przepisy: ZbiorPrzepisow,
    klucz: str,
    dzien: date,
    wartosc: Decimal,
    jednostka: Jednostka,
    podstawa: Podstawa,
) -> None:
    odczyt = przepisy.wartosc(klucz, dzien)
    assert odczyt.wartosc == wartosc
    assert odczyt.jednostka is jednostka
    assert podstawa in odczyt.podstawy
