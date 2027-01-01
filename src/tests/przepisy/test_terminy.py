"""Liczenie terminów: każdy wiersz tabeli „Terminy ze zbioru” i przykłady z przyjęcia."""

from datetime import date

import pytest

from eliczydlo.przepisy.kalendarz import czy_roboczy
from eliczydlo.przepisy.terminy import (
    DataRoku,
    DzienMiesiaca,
    JednostkaOdstepu,
    Odstep,
    Przesuniecie,
    TegoDnia,
    Wzor,
    policz,
    przesun,
    przesuniecie_z_tekstu,
    wzor_z_danych,
)

_NASTEPNY = Przesuniecie.NASTEPNY_ROBOCZY
_POPRZEDNI = Przesuniecie.POPRZEDNI_ROBOCZY
_BRAK = Przesuniecie.BRAK

_DNI = JednostkaOdstepu.DNI
_DNI_ROBOCZE = JednostkaOdstepu.DNI_ROBOCZE
_DNI_POWSZEDNIE = JednostkaOdstepu.DNI_POWSZEDNIE
_TYGODNIE = JednostkaOdstepu.TYGODNIE
_MIESIACE = JednostkaOdstepu.MIESIACE
_LATA = JednostkaOdstepu.LATA

# Wiersze: wzór, zdarzenie, przesunięcie, dzień ustawowy i wynik po przesunięciu, jak w tabeli.
_WIERSZE_TABELI: tuple[tuple[Wzor, date, Przesuniecie, date, date], ...] = (
    # dzień następnego miesiąca, O2-025 zaliczka PIT
    (DzienMiesiaca(1, 20), date(2027, 5, 31), _NASTEPNY, date(2027, 6, 20), date(2027, 6, 21)),
    # dzień miesiąca po kwartale, V3-133 wpłata VAT
    (DzienMiesiaca(1, 25), date(2027, 3, 31), _NASTEPNY, date(2027, 4, 25), date(2027, 4, 26)),
    # dzień drugiego miesiąca kwartału od początku okresu, O2-022 deklaracje kwartalne VAT
    (DzienMiesiaca(1, 25), date(2027, 7, 1), _NASTEPNY, date(2027, 8, 25), date(2027, 8, 25)),
    # koniec miesiąca po kwartale, upływa też w dniu wolnym, V3-089 OSS
    (DzienMiesiaca(1, None), date(2027, 9, 30), _BRAK, date(2027, 10, 31), date(2027, 10, 31)),
    # koniec N-tego miesiąca po roku podatkowym, S3-065 CIT-8E
    (DzienMiesiaca(3, None), date(2026, 12, 31), _NASTEPNY, date(2027, 3, 31), date(2027, 3, 31)),
    # to samo, jedenasty miesiąc, O2-032 TPR
    (DzienMiesiaca(11, None), date(2026, 12, 31), _NASTEPNY, date(2027, 11, 30), date(2027, 11, 30)),
    # w miesiącu zdarzenia, P6-006 wpis środka trwałego
    (DzienMiesiaca(0, None), date(2027, 5, 12), _BRAK, date(2027, 5, 31), date(2027, 5, 31)),
    # koniec miesiąca przed okresem, V1-050 metoda kasowa
    (DzienMiesiaca(-1, None), date(2027, 4, 1), _NASTEPNY, date(2027, 3, 31), date(2027, 3, 31)),
    # przed początkiem miesiąca, V1-005 rezygnacja ze zwolnienia
    (DzienMiesiaca(-1, None), date(2027, 6, 1), _BRAK, date(2027, 5, 31), date(2027, 5, 31)),
    # wypłata w pierwszych 10 dniach, O2-054 wynagrodzenie
    (DzienMiesiaca(1, 10), date(2027, 9, 30), _POPRZEDNI, date(2027, 10, 10), date(2027, 10, 8)),
    # ostatni dzień roboczy poprzedniego miesiąca, R2-136 kurs do rekompensaty
    (DzienMiesiaca(-1, None), date(2027, 3, 10), _POPRZEDNI, date(2027, 2, 28), date(2027, 2, 26)),
    # data w następnym roku z najwcześniejszym dniem, O2-027 PIT-36L
    (DataRoku(1, 4, 30), date(2026, 12, 31), _NASTEPNY, date(2027, 4, 30), date(2027, 4, 30)),
    # koniec lutego, O2-057 PIT-11 dla podatnika
    (DataRoku(1, 2, None), date(2027, 12, 31), _NASTEPNY, date(2028, 2, 29), date(2028, 2, 29)),
    # stan na dzień poprzedniego roku, W1-110 liczba ubezpieczonych
    (DataRoku(-1, 11, 30), date(2027, 3, 15), _BRAK, date(2026, 11, 30), date(2026, 11, 30)),
    # pierwszy dzień roboczy miesiąca, P3-003 i P6-056 kurs euro
    (DataRoku(-1, 10, 1), date(2029, 1, 1), _NASTEPNY, date(2028, 10, 1), date(2028, 10, 2)),
    # koniec roku po latach, przedawnienie, Ordynacja art. 70 § 1
    (DataRoku(5, 12, 31), date(2027, 4, 30), _BRAK, date(2032, 12, 31), date(2032, 12, 31)),
    # dni po zdarzeniu, O2-058 zgłoszenie do ZUS
    (Odstep(_DNI, 7, False), date(2026, 12, 24), _NASTEPNY, date(2026, 12, 31), date(2026, 12, 31)),
    # następny dzień roboczy, O2-048 offline24
    (Odstep(_DNI_ROBOCZE, 1, False), date(2027, 4, 30), _BRAK, date(2027, 5, 4), date(2027, 5, 4)),
    # dni robocze po zdarzeniu, O2-049 awaria KSeF
    (Odstep(_DNI_ROBOCZE, 7, False), date(2027, 1, 4), _BRAK, date(2027, 1, 14), date(2027, 1, 14)),
    # odstęp w tygodniach, S5b-106 drugie zawiadomienie
    (Odstep(_TYGODNIE, 2, False), date(2027, 6, 1), _BRAK, date(2027, 6, 15), date(2027, 6, 15)),
    # miesiące po zdarzeniu, O1-038 korekta z niższą stawką odsetek
    (Odstep(_MIESIACE, 6, False), date(2027, 2, 25), _NASTEPNY, date(2027, 8, 25), date(2027, 8, 25)),
    # miesiąc od końca kwartału, upływa też w dniu wolnym, V1-044 informacja SME
    (Odstep(_MIESIACE, 1, False), date(2026, 12, 31), _BRAK, date(2027, 1, 31), date(2027, 1, 31)),
    # lata po zdarzeniu, S5a-013 roszczenia do zbywcy udziału
    (Odstep(_LATA, 3, False), date(2027, 6, 15), _BRAK, date(2030, 6, 15), date(2030, 6, 15)),
    # przed dniem, V1-003 i V1-004 VAT-R
    (Odstep(_DNI, 1, True), date(2027, 6, 1), _BRAK, date(2027, 5, 31), date(2027, 5, 31)),
    # co najmniej N dni przed, S2b-043 umowa grupy podatkowej
    (Odstep(_DNI, 45, True), date(2028, 1, 1), _BRAK, date(2027, 11, 17), date(2027, 11, 17)),
    # dni robocze przed, W2-057 umowa o zarządzanie PPK
    (Odstep(_DNI_ROBOCZE, 10, True), date(2027, 2, 1), _BRAK, date(2027, 1, 18), date(2027, 1, 18)),
    # ostatni dzień roboczy przed, O2-015 kurs NBP
    (Odstep(_DNI_ROBOCZE, 1, True), date(2027, 1, 4), _BRAK, date(2026, 12, 31), date(2026, 12, 31)),
    # tygodnie przed, S5a-022 zgromadzenie wspólników
    (Odstep(_TYGODNIE, 2, True), date(2027, 6, 30), _BRAK, date(2027, 6, 16), date(2027, 6, 16)),
    # miesiące przed, S5b-107 plan połączenia
    (Odstep(_MIESIACE, 1, True), date(2027, 6, 15), _BRAK, date(2027, 5, 15), date(2027, 5, 15)),
    # dni powszednie po zdarzeniu, wydanie dokumentów
    (Odstep(_DNI_POWSZEDNIE, 2, False), date(2027, 1, 15), _BRAK, date(2027, 1, 18), date(2027, 1, 18)),
    # dzień roboczy od daty z pisma, N11 termin z liczbą dni od użytkownika
    (TegoDnia(), date(2027, 1, 10), _NASTEPNY, date(2027, 1, 10), date(2027, 1, 11)),
)

_NAZWY_WIERSZY = (
    "dzien_nastepnego_miesiaca_O2-025",
    "dzien_miesiaca_po_kwartale_V3-133",
    "dzien_drugiego_miesiaca_kwartalu_O2-022",
    "koniec_miesiaca_po_kwartale_V3-089",
    "koniec_n_tego_miesiaca_po_roku_S3-065",
    "jedenasty_miesiac_O2-032",
    "w_miesiacu_zdarzenia_P6-006",
    "koniec_miesiaca_przed_okresem_V1-050",
    "przed_poczatkiem_miesiaca_V1-005",
    "wyplata_w_pierwszych_10_dniach_O2-054",
    "ostatni_dzien_roboczy_poprzedniego_miesiaca_R2-136",
    "data_w_nastepnym_roku_O2-027",
    "koniec_lutego_O2-057",
    "stan_na_dzien_poprzedniego_roku_W1-110",
    "pierwszy_dzien_roboczy_miesiaca_P3-003",
    "koniec_roku_po_latach_przedawnienie",
    "dni_po_zdarzeniu_O2-058",
    "nastepny_dzien_roboczy_O2-048",
    "dni_robocze_po_zdarzeniu_O2-049",
    "odstep_w_tygodniach_S5b-106",
    "miesiace_po_zdarzeniu_O1-038",
    "miesiac_od_konca_kwartalu_V1-044",
    "lata_po_zdarzeniu_S5a-013",
    "przed_dniem_V1-003",
    "co_najmniej_45_dni_przed_S2b-043",
    "dni_robocze_przed_W2-057",
    "ostatni_dzien_roboczy_przed_O2-015",
    "tygodnie_przed_S5a-022",
    "miesiace_przed_S5b-107",
    "dni_powszednie_po_zdarzeniu_N10-2",
    "dzien_roboczy_od_daty_z_pisma_N11",
)


def test_tabela_ma_31_wierszy() -> None:
    assert len(_WIERSZE_TABELI) == 31
    assert len(_NAZWY_WIERSZY) == len(_WIERSZE_TABELI)


@pytest.mark.parametrize(
    ("wzor", "zdarzenie", "przesuniecie", "ustawowo", "wynik"),
    _WIERSZE_TABELI,
    ids=_NAZWY_WIERSZY,
)
def test_wiersz_tabeli_terminow(
    wzor: Wzor, zdarzenie: date, przesuniecie: Przesuniecie, ustawowo: date, wynik: date
) -> None:
    dzien_ustawowy = policz(wzor, zdarzenie)
    assert dzien_ustawowy == ustawowo
    assert przesun(dzien_ustawowy, przesuniecie) == wynik


def test_najwczesniejszy_dzien_z_drugiego_wzoru() -> None:
    # O2-027: najwcześniej 15.02.2027, a termin 30.04.2027 liczy się od tego samego zdarzenia
    assert policz(DataRoku(1, 2, 15), date(2026, 12, 31)) == date(2027, 2, 15)


def test_miesiac_od_31_01_2027_to_28_02_2027_a_po_przesunieciu_1_03_2027() -> None:
    wzor = Odstep(_MIESIACE, 1, False)
    ustawowo = policz(wzor, date(2027, 1, 31))
    assert ustawowo == date(2027, 2, 28)
    assert przesun(ustawowo, _NASTEPNY) == date(2027, 3, 1)


def test_3_lata_od_29_02_2028_to_28_02_2031() -> None:
    assert policz(Odstep(_LATA, 3, False), date(2028, 2, 29)) == date(2031, 2, 28)


def test_5_dni_od_5_01_2027_to_niedziela_10_01_2027() -> None:
    dzien = policz(Odstep(_DNI, 5, False), date(2027, 1, 5))
    assert dzien == date(2027, 1, 10)
    assert czy_roboczy(dzien) is False


def test_2_dni_powszednie_od_piatku_15_01_2027_to_poniedzialek_18_01_2027() -> None:
    assert policz(Odstep(_DNI_POWSZEDNIE, 2, False), date(2027, 1, 15)) == date(2027, 1, 18)


def test_tego_dnia_zwraca_zdarzenie() -> None:
    assert policz(TegoDnia(), date(2027, 1, 10)) == date(2027, 1, 10)


_DANE_WZOROW: tuple[tuple[dict[str, object], Wzor], ...] = (
    ({"typ": "dzien_miesiaca", "miesiecy_po": 1, "dzien": "ostatni"}, DzienMiesiaca(1, None)),
    ({"typ": "dzien_miesiaca", "miesiecy_po": -1, "dzien": 25}, DzienMiesiaca(-1, 25)),
    ({"typ": "data_roku", "lat_po": 1, "miesiac": 2, "dzien": "ostatni"}, DataRoku(1, 2, None)),
    ({"typ": "tego_dnia"}, TegoDnia()),
    ({"typ": "po_dniach", "liczba": 7}, Odstep(_DNI, 7, False)),
    ({"typ": "przed_dniach_roboczych", "liczba": 10}, Odstep(_DNI_ROBOCZE, 10, True)),
    ({"typ": "po_dniach_powszednich", "liczba": 2}, Odstep(_DNI_POWSZEDNIE, 2, False)),
    ({"typ": "przed_tygodniach", "liczba": 2}, Odstep(_TYGODNIE, 2, True)),
    ({"typ": "po_miesiacach", "liczba": 6}, Odstep(_MIESIACE, 6, False)),
    ({"typ": "przed_miesiacach", "liczba": 1}, Odstep(_MIESIACE, 1, True)),
    ({"typ": "po_latach", "liczba": 3}, Odstep(_LATA, 3, False)),
)


@pytest.mark.parametrize(("dane", "wzor"), _DANE_WZOROW)
def test_wzor_z_danych_daje_wzor_z_typu(dane: dict[str, object], wzor: Wzor) -> None:
    assert wzor_z_danych(dane) == wzor


@pytest.mark.parametrize(
    "dane",
    [
        {"typ": "po_dniach", "liczba": 0},
        {"typ": "po_dniach", "liczba": True},
        {"typ": "po_dniach", "liczba": 3.5},
        {"typ": "dzien_miesiaca", "miesiecy_po": 1, "dzien": 32},
        # Dzień stały od 29 do 31 nie istnieje w każdym miesiącu, więc wzór go nie przycina, tylko odrzuca.
        {"typ": "dzien_miesiaca", "miesiecy_po": 1, "dzien": 31},
        {"typ": "dzien_miesiaca", "miesiecy_po": 1, "dzien": 29},
        {"typ": "data_roku", "lat_po": 1, "miesiac": 13, "dzien": 1},
        # Data stała z dniem, którego nie ma w każdym roku, nie ma jednego dnia, więc wzór jej nie przycina.
        {"typ": "data_roku", "lat_po": 1, "miesiac": 4, "dzien": 31},
        {"typ": "data_roku", "lat_po": 1, "miesiac": 2, "dzien": 29},
        # Dni powszednie przed zdarzeniem nie ma w zapisie terminów, więc to błąd danych.
        {"typ": "przed_dniach_powszednich", "liczba": 2},
        {"typ": "nieznany"},
    ],
)
def test_wzor_z_danych_odrzuca_bledne_dane(dane: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        wzor_z_danych(dane)


def test_miesiac_od_31_03_2027_to_30_04_2027_art_12_par_3() -> None:
    # Dzień zdarzenia nie istnieje w miesiącu wyniku, więc wynik to ostatni dzień miesiąca (art. 12 § 3 Ordynacji).
    assert policz(Odstep(_MIESIACE, 1, False), date(2027, 3, 31)) == date(2027, 4, 30)


def test_data_roku_bez_dnia_w_miesiacu_to_blad_a_nie_przyciecie() -> None:
    with pytest.raises(ValueError):
        policz(DataRoku(0, 4, 31), date(2027, 1, 1))


def test_przesuniecie_z_tekstu_zna_trzy_sposoby() -> None:
    assert przesuniecie_z_tekstu("NASTEPNY_ROBOCZY") is _NASTEPNY
    assert przesuniecie_z_tekstu("POPRZEDNI_ROBOCZY") is _POPRZEDNI
    assert przesuniecie_z_tekstu("BRAK") is _BRAK


def test_nieznane_przesuniecie_to_blad_danych() -> None:
    with pytest.raises(ValueError):
        przesuniecie_z_tekstu("OB")
