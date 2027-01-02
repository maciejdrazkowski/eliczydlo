"""Przykłady N11-1-1 (odsetki za zwłokę): każdy wiersz z przykładów ma własny test z wartością z przykładu.

Oczekiwane wartości są przepisane z przykładów, a nie wyliczone kodem. Surowa kwota z przykładu to liczba z „…”, więc porównanie idzie z tolerancją 0,001 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ordynacja.dane_odsetki import (
    DaneOdsetek,
    OkresBezOdsetek,
    PowodBezOdsetek,
    RodzajStawki,
)
from eliczydlo.moduly.ordynacja.reguly_odsetki import ODSETKI
from eliczydlo.moduly.ordynacja.usluga_odsetki import okresy_do_liczenia
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.slad import Obliczenie
from tests.moduly.ordynacja.przepisy_odsetki import PrzepisyOdsetek

CECHY = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
PRZEPISY = PrzepisyOdsetek()
ZERO = Decimal(0)
TOLERANCJA = Decimal("0.001")

POZ = RodzajStawki.PODSTAWOWA
_OP_56C = Podstawa("DU/1997/926", "art. 56c")


def _policz(
    kwota: str,
    od: date,
    do: date,
    rodzaj: RodzajStawki = POZ,
    bez: tuple[OkresBezOdsetek, ...] = (),
    surowe_wczesniej: str = "0",
    odsetki_wczesniej: str = "0",
) -> Obliczenie:
    okresy = okresy_do_liczenia(od, do, bez)
    dane = DaneOdsetek(
        kwota=Decimal(kwota),
        okresy=okresy,
        zaplata=do,
        rodzaj=rodzaj,
        surowe_wczesniej=Decimal(surowe_wczesniej),
        odsetki_wczesniej=Decimal(odsetki_wczesniej),
    )
    return policz(ODSETKI, dane, cechy=CECHY, na_dzien=do, przepisy=PRZEPISY)


def _sprawdz(o: Obliczenie, surowe: str, odsetki: int) -> None:
    assert abs(o.kwota("odsetki_surowe").wartosc - Decimal(surowe)) < TOLERANCJA
    assert o.kwota("odsetki").wartosc == Decimal(odsetki)


# Wiersze 1-01 do 1-12: kwota, okres, rodzaj stawki, wcześniejsze wpłaty, surowe i wynik z przykładu.
WIERSZE_ZWLOKI: tuple[tuple[str, str, date, date, RodzajStawki, str, str, str, int], ...] = (
    ("1-01", "10000", date(2026, 3, 1), date(2026, 3, 31), POZ, "0", "0", "89.726", 90),
    ("1-02", "1058.50", date(2025, 10, 12), date(2025, 11, 5), POZ, "0", "0", "8.70", 0),
    ("1-03", "1058.51", date(2025, 10, 12), date(2025, 11, 5), POZ, "0", "0", "8.70008", 9),
    ("1-04", "1058.49", date(2025, 10, 12), date(2025, 11, 5), POZ, "0", "0", "8.69992", 0),
    ("1-05", "1277.50", date(2025, 10, 12), date(2025, 11, 5), POZ, "0", "0", "10.50", 11),
    ("1-06", "1277.49", date(2025, 10, 12), date(2025, 11, 5), POZ, "0", "0", "10.49992", 10),
    ("1-07", "10000", date(2025, 1, 1), date(2025, 1, 31), POZ, "0", "0", "123.150", 123),
    ("1-09", "10000", date(2026, 3, 1), date(2026, 3, 31), RodzajStawki.OBNIZONA, "0", "0", "44.863", 45),
    ("1-10", "10000", date(2026, 3, 1), date(2026, 3, 31), RodzajStawki.PODWYZSZONA, "0", "0", "134.589", 135),
    ("1-11", "1000", date(2026, 4, 1), date(2026, 4, 10), POZ, "8", "0", "10.8767", 11),
    ("1-12", "1000", date(2026, 4, 1), date(2026, 4, 10), POZ, "8", "5", "10.8767", 6),
)


@pytest.mark.parametrize(
    ("nr", "kwota", "od", "do", "rodzaj", "surowe_wczesniej", "odsetki_wczesniej", "surowe", "odsetki"),
    WIERSZE_ZWLOKI,
    ids=[wiersz[0] for wiersz in WIERSZE_ZWLOKI],
)
def test_przyklad_odsetki_za_zwloke(
    nr: str,
    kwota: str,
    od: date,
    do: date,
    rodzaj: RodzajStawki,
    surowe_wczesniej: str,
    odsetki_wczesniej: str,
    surowe: str,
    odsetki: int,
) -> None:
    o = _policz(kwota, od, do, rodzaj, (), surowe_wczesniej, odsetki_wczesniej)
    _sprawdz(o, surowe, odsetki)


def test_przyklad_1_08_okres_bez_odsetek_dzieli_okres() -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 4, 11), date(2026, 4, 20)), PowodBezOdsetek.ODWOLANIE),)
    o = _policz("10000", date(2026, 4, 1), date(2026, 4, 30), POZ, bez)
    _sprawdz(o, "57.534", 58)


def test_przyklad_1_13_od_po_do_daje_zero() -> None:
    o = _policz("10000", date(2026, 4, 2), date(2026, 4, 1))
    _sprawdz(o, "0", 0)


def test_przyklad_1_18_korekta_organu_odejmuje_dni_z_pisma() -> None:
    bez = (OkresBezOdsetek(Okres(date(2027, 5, 1), date(2027, 6, 14)), PowodBezOdsetek.KOREKTA_ORGANU),)
    o = _policz("10000", date(2027, 5, 1), date(2027, 6, 30), POZ, bez)
    _sprawdz(o, "46.027", 46)


def test_przyklad_1_19_wplata_po_akceptacji_bez_dni_zwloki() -> None:
    bez = (OkresBezOdsetek(Okres(date(2027, 5, 1), date(2027, 5, 20)), PowodBezOdsetek.WPLATA_PO_AKCEPTACJI),)
    o = _policz("10000", date(2027, 5, 1), date(2027, 5, 20), POZ, bez)
    _sprawdz(o, "0", 0)


def test_przyklad_1_35_podanie_o_umorzenie_odejmuje_okres() -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 4, 11), date(2026, 6, 20)), PowodBezOdsetek.PO_PODANIU_O_UMORZENIE),)
    o = _policz("10000", date(2026, 4, 1), date(2026, 6, 30), POZ, bez)
    _sprawdz(o, "57.534", 58)


def test_przyklad_1_36_podanie_o_raty_odejmuje_okres() -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 4, 11), date(2026, 6, 20)), PowodBezOdsetek.PO_PODANIU_O_RATY),)
    o = _policz("10000", date(2026, 4, 1), date(2026, 6, 30), POZ, bez)
    _sprawdz(o, "57.534", 58)


# Wiersze 1-20 do 1-34: kwota 100 000 zł, jeden dzień zwłoki w każdym oknie stawki.
WIERSZE_STAWKI: tuple[tuple[str, date, date, str, int], ...] = (
    ("1-20", date(2025, 5, 7), date(2025, 5, 7), "39.726", 40),
    ("1-21", date(2025, 5, 8), date(2025, 5, 8), "36.986", 37),
    ("1-22", date(2025, 5, 7), date(2025, 5, 8), "76.712", 77),
    ("1-23", date(2025, 7, 2), date(2025, 7, 2), "36.986", 37),
    ("1-24", date(2025, 7, 3), date(2025, 7, 3), "35.616", 36),
    ("1-25", date(2025, 9, 3), date(2025, 9, 3), "35.616", 36),
    ("1-26", date(2025, 9, 4), date(2025, 9, 4), "34.246", 34),
    ("1-27", date(2025, 10, 8), date(2025, 10, 8), "34.246", 34),
    ("1-28", date(2025, 10, 9), date(2025, 10, 9), "32.876", 33),
    ("1-29", date(2025, 11, 5), date(2025, 11, 5), "32.876", 33),
    ("1-30", date(2025, 11, 6), date(2025, 11, 6), "31.506", 32),
    ("1-31", date(2025, 12, 3), date(2025, 12, 3), "31.506", 32),
    ("1-32", date(2025, 12, 4), date(2025, 12, 4), "30.136", 30),
    ("1-33", date(2026, 3, 4), date(2026, 3, 4), "30.136", 30),
    ("1-34", date(2026, 3, 5), date(2026, 3, 5), "28.767", 29),
)


@pytest.mark.parametrize(
    ("nr", "od", "do", "surowe", "odsetki"),
    WIERSZE_STAWKI,
    ids=[wiersz[0] for wiersz in WIERSZE_STAWKI],
)
def test_przyklad_zmiana_stawki_odsetek(nr: str, od: date, do: date, surowe: str, odsetki: int) -> None:
    o = _policz("100000", od, do)
    _sprawdz(o, surowe, odsetki)


def test_przyklad_1_14_brak_stawki_przed_5_10_2023() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz("10000", date(2023, 10, 1), date(2025, 1, 10))
    assert blad.value.kod == "przepisy.brak_wartosci"


def test_przyklad_1_15_kwota_ujemna() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz("-0.01", date(2026, 4, 1), date(2026, 4, 30))
    assert blad.value.kod == "ordynacja.kwota_ujemna"


def test_przyklad_1_16_okres_bez_odsetek_poza_zwloka() -> None:
    bez = (OkresBezOdsetek(Okres(date(2026, 5, 1), date(2026, 5, 5)), PowodBezOdsetek.ODWOLANIE),)
    with pytest.raises(Odmowa) as blad:
        okresy_do_liczenia(date(2026, 4, 1), date(2026, 4, 30), bez)
    assert blad.value.kod == "ordynacja.okres_bez_odsetek_poza"


def test_przyklad_1_17_zaplata_przed_poczatkiem_reguly() -> None:
    with pytest.raises(Odmowa) as blad:
        _policz("10000", date(2024, 12, 1), date(2024, 12, 16))
    assert blad.value.kod == "przepisy.brak_reguly"


def test_podzial_okresu_na_stawki_pokazuje_art_56c_przy_odcinku_po_zmianie() -> None:
    # Stopa zmieniła się 5.03.2026, więc okres od 2.03 dzieli się na dwa odcinki.
    # Art. 56c ma być tylko przy odcinku po zmianie, a nie przy pierwszym odcinku.
    o = _policz("100000", date(2026, 3, 2), date(2026, 3, 10))
    assert _OP_56C in o.kwota("licznik@2026-03-05").przepisy
    assert _OP_56C not in o.kwota("licznik@2026-03-02").przepisy
