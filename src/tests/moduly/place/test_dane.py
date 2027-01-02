"""Dane przepisów płacowych z kroku N06-place-1-1.

Wartości są przepisane z opisu kroku i przykładów D-01 do D-04, a nie liczone kodem.
"""

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.odmowa import Odmowa


def _wartosc(klucz: str, dzien: date) -> Decimal:
    return wczytaj().wartosc(klucz, dzien).wartosc


def _kod_odmowy(klucz: str, dzien: date) -> str:
    with pytest.raises(Odmowa) as blad:
        wczytaj().wartosc(klucz, dzien)
    return blad.value.kod


# D-01: stawka FP ma tylko okno 2026, a na 2027 program odmawia.
def test_d01_fp_stawka_31_12_2026_daje_0_01() -> None:
    assert _wartosc("rdzen.fp_stawka", date(2026, 12, 31)) == Decimal("0.01")


def test_d01_fp_stawka_1_01_2027_daje_brak_wartosci() -> None:
    assert _kod_odmowy("rdzen.fp_stawka", date(2027, 1, 1)) == "przepisy.brak_wartosci"


def test_fs_stawka_2026_daje_0_0145() -> None:
    assert _wartosc("rdzen.fs_stawka", date(2026, 12, 31)) == Decimal("0.0145")


def test_fgsp_stawka_2026_daje_0_001() -> None:
    assert _wartosc("rdzen.fgsp_stawka", date(2026, 12, 31)) == Decimal("0.001")


# D-02: minimalna stawka godzinowa z rozporządzeń na 2026 i 2027 rok.
def test_d02_minimalna_stawka_godzinowa_31_12_2026_daje_31_40() -> None:
    assert _wartosc("place.minimalna_stawka_godzinowa", date(2026, 12, 31)) == Decimal("31.40")


def test_d02_minimalna_stawka_godzinowa_1_01_2027_daje_32_30() -> None:
    assert _wartosc("place.minimalna_stawka_godzinowa", date(2027, 1, 1)) == Decimal("32.30")


def test_minimalna_stawka_godzinowa_1_01_2028_to_brak_wartosci() -> None:
    assert _kod_odmowy("place.minimalna_stawka_godzinowa", date(2028, 1, 1)) == "przepisy.brak_wartosci"


# D-03: 20.06.2026 to sobota, więc zaliczka za maj płatna 22.06.2026.
def test_d03_termin_zaliczki_zdarzenie_31_05_2026_daje_22_06_2026() -> None:
    termin = wczytaj().termin("place.termin_zaliczki_pracownika", date(2026, 5, 31))
    assert termin.dzien == date(2026, 6, 22)


# D-04: 20.04.2026 to poniedziałek, więc termin przypada tego dnia.
def test_d04_termin_zaliczki_zdarzenie_31_03_2026_daje_20_04_2026() -> None:
    termin = wczytaj().termin("place.termin_zaliczki_pracownika", date(2026, 3, 31))
    assert termin.dzien == date(2026, 4, 20)


# Dane wspólne: stawka rentowa to suma udziału ubezpieczonego i płatnika, czyli 0,08 jak w zus.
def test_dane_stawka_rentowa_to_suma_udzialow_0_08() -> None:
    dzien = date(2026, 1, 1)
    ubezpieczony = _wartosc("place.rentowa_ubezpieczony", dzien)
    platnik = _wartosc("place.rentowa_platnik", dzien)
    assert ubezpieczony + platnik == Decimal("0.08")


def test_fep_stopa_daje_1_5_procent() -> None:
    assert _wartosc("place.fep_stopa", date(2026, 1, 1)) == Decimal("0.015")


def test_wiek_ucznia_zlecenie_daje_26() -> None:
    assert _wartosc("place.wiek_ucznia_zlecenie", date(2026, 1, 1)) == Decimal("26")


def test_udzial_emerytalny_ubezpieczonego_daje_0_5() -> None:
    assert _wartosc("place.emerytalna_udzial_ubezpieczonego", date(2026, 1, 1)) == Decimal("0.5")


def test_rentowa_ubezpieczony_daje_0_015() -> None:
    assert _wartosc("place.rentowa_ubezpieczony", date(2026, 1, 1)) == Decimal("0.015")


def test_rentowa_platnik_daje_0_065() -> None:
    assert _wartosc("place.rentowa_platnik", date(2026, 1, 1)) == Decimal("0.065")


def test_wniosek_31c_limit_daje_30000() -> None:
    assert _wartosc("place.wniosek_31c_limit", date(2026, 1, 1)) == Decimal("30000")


@pytest.mark.parametrize(
    ("klucz", "oczekiwana"),
    [
        ("place.kup_miesieczne", Decimal("250")),
        ("place.kup_roczne", Decimal("3000")),
        ("place.kup_dojazd_miesieczne", Decimal("300")),
        ("place.kup_dojazd_roczne", Decimal("3600")),
        ("place.kup_wiele_roczne", Decimal("4500")),
        ("place.kup_wiele_dojazd_roczne", Decimal("5400")),
        ("place.kup_zlecenie_stawka", Decimal("0.20")),
        ("place.kup_autorskie_stawka", Decimal("0.50")),
    ],
)
def test_koszty_uzyskania_przychodu(klucz: str, oczekiwana: Decimal) -> None:
    assert _wartosc(klucz, date(2026, 1, 1)) == oczekiwana


def test_ryczalt_12_stawka_daje_0_12() -> None:
    assert _wartosc("place.ryczalt_12_stawka", date(2026, 1, 1)) == Decimal("0.12")


def test_ryczalt_12_limit_daje_200() -> None:
    assert _wartosc("place.ryczalt_12_limit", date(2026, 1, 1)) == Decimal("200")


def test_samochod_dni_miesiaca_daje_30() -> None:
    assert _wartosc("place.samochod_dni_miesiaca", date(2026, 1, 1)) == Decimal("30")


def test_zwolnienie_fp_okres_kody_z_miesiacami() -> None:
    dzien = date(2025, 6, 1)
    tabela = wczytaj().tabela("place.zwolnienie_fp_okres", dzien)
    wynik = {
        wiersz.kod: wiersz.wartosc(f"place.zwolnienie_fp_okres/{wiersz.kod}/miesiace").wartosc
        for wiersz in tabela.wiersze
    }
    assert wynik == {"powrot_z_urlopu": Decimal("36"), "bezrobotny_50": Decimal("12"), "bezrobotny_do_30": Decimal("12")}


def test_zwolnienie_fp_okres_przed_2025_06_01_to_brak_wartosci() -> None:
    with pytest.raises(Odmowa) as blad:
        wczytaj().tabela("place.zwolnienie_fp_okres", date(2025, 5, 31))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_pomniejszenie_mianownik_kody_1_2_3_daja_12_24_36() -> None:
    tabela = wczytaj().tabela("place.pomniejszenie_mianownik", date(2026, 1, 1))
    wynik = {
        wiersz.kod: wiersz.wartosc(f"place.pomniejszenie_mianownik/{wiersz.kod}/mianownik").wartosc
        for wiersz in tabela.wiersze
    }
    assert wynik == {"1": Decimal("12"), "2": Decimal("24"), "3": Decimal("36")}


def test_samochod_ryczalt_kody_daja_250_i_400() -> None:
    tabela = wczytaj().tabela("place.samochod_ryczalt", date(2026, 1, 1))
    wynik = {
        wiersz.kod: wiersz.wartosc(f"place.samochod_ryczalt/{wiersz.kod}/kwota").wartosc
        for wiersz in tabela.wiersze
    }
    assert wynik == {"do_60_kw_albo_elektryczny": Decimal("250"), "pozostale": Decimal("400")}


def test_limit_przychodow_zwolnionych_daje_85528() -> None:
    assert _wartosc("rdzen.limit_przychodow_zwolnionych", date(2026, 1, 1)) == Decimal("85528")


def test_wiek_ulgi_mlodych_daje_26() -> None:
    assert _wartosc("rdzen.wiek_ulgi_mlodych", date(2026, 1, 1)) == Decimal("26")


def test_wiek_ulgi_seniora_daje_60_dla_kobiety_i_65_dla_mezczyzny() -> None:
    dzien = date(2026, 1, 1)
    assert _wartosc("rdzen.wiek_ulgi_seniora_kobiety", dzien) == Decimal("60")
    assert _wartosc("rdzen.wiek_ulgi_seniora_mezczyzny", dzien) == Decimal("65")


def test_ulga_powrot_lata_daje_4() -> None:
    assert _wartosc("rdzen.ulga_powrot_lata", date(2026, 1, 1)) == Decimal("4")


def test_wiek_fp_daje_55_dla_kobiety_i_60_dla_mezczyzny_od_2025_06_01() -> None:
    dzien = date(2025, 6, 1)
    assert _wartosc("rdzen.fp_wiek_kobiety", dzien) == Decimal("55")
    assert _wartosc("rdzen.fp_wiek_mezczyzny", dzien) == Decimal("60")
