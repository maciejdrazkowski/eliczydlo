"""Kwalifikacja składnika, wartość początkowa i ulepszenie środka CIT, art. 16a do 16g.

Oczekiwane wartości są przepisane z przykładów kroku N09-3-15 (`N09-cit-3z4.przyklady.md`), bez poprawek.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_amortyzacja
from eliczydlo.moduly.cit.dane_wartosc_poczatkowa import (
    DaneKwalifikacjiCit,
    DaneUlepszeniaCit,
    DaneWartosciCit,
    DanePrzyjeciaCit,
    SposobNabyciaCit,
)
from eliczydlo.moduly.cit.operacje_amortyzacja import OPERACJE_AMORTYZACJA, PolecenieWartosciPoczatkowej
from eliczydlo.moduly.cit.reguly_wartosc_poczatkowa import (
    WYBOR_KWALIFIKACJA,
    WYBOR_ULEPSZENIE,
    WYBOR_WARTOSC,
)
from eliczydlo.przepisy.zbior import wczytaj as wczytaj_przepisy
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
PRZYJETO = date(2026, 5, 15)
ULEPSZENIE_NA_DZIEN = date(2026, 12, 31)


def _licz[D](wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=na_dzien, przepisy=wczytaj_przepisy())


# Wiersz bazowy z przykładu: przyjęto 15.05.2026, wartość 20 000, okres 24 miesiące, pola w `brak`.
_BAZA_KWALIFIKACJI = DaneKwalifikacjiCit(
    grunt_lub_mieszkanie_lub_sztuka=False,
    wartosc_poczatkowa=Decimal(20000),
    okres_uzywania_miesiecy=24,
    bez_wzgledu_na_okres=False,
    nabyte_od_innego=None,
    data_przyjecia=PRZYJETO,
    data_wprowadzenia=None,
    koszt_od_razu=None,
)


def _kwalifikacja(**zmiany: object) -> DaneKwalifikacjiCit:
    return replace(_BAZA_KWALIFIKACJI, **zmiany)


def _wartosc(sposob: SposobNabyciaCit, **zmiany: object) -> DaneWartosciCit:
    baza = DaneWartosciCit(
        sposob=sposob,
        cena_nabycia=Decimal(0),
        vat_nieodliczony=Decimal(0),
        koszty_zakupu=Decimal(0),
        roznice_kursowe=Decimal(0),
        montaz=Decimal(0),
        koszt_wytworzenia=None,
        wartosc_rynkowa=None,
        wartosc_z_umowy=None,
        wartosc_ustalona=None,
        przychod_czesciowy=None,
    )
    return replace(baza, **zmiany)


def _ulepszenie(prace: str, wczesniej: str, wzrost: bool | None, czesci: tuple[str, ...] = ()) -> DaneUlepszeniaCit:
    return DaneUlepszeniaCit(
        prace=Decimal(prace),
        prace_wczesniej_w_roku=Decimal(wczesniej),
        wzrost_wartosci_uzytkowej=wzrost,
        czesci=tuple(Decimal(c) for c in czesci),
    )


def _wynik(o: Obliczenie, klucz: str) -> Decimal:
    return o.kwota(klucz).wartosc


def _ustalenie(o: Obliczenie, klucz: str) -> object:
    return o.ustalenie(klucz).wartosc


# Kwalifikacja, przykłady 001 do 017 kroku N09-3-15.
@pytest.mark.parametrize(
    ("dane", "na_dzien", "tryb", "ponad_rok", "miesiac_kosztu", "ujawnienie"),
    [
        (_kwalifikacja(), PRZYJETO, "amortyzacja", True, None, None),
        (_kwalifikacja(grunt_lub_mieszkanie_lub_sztuka=True), PRZYJETO, "bez_amortyzacji", None, None, None),
        (
            _kwalifikacja(wartosc_poczatkowa=Decimal(10000), koszt_od_razu=True),
            PRZYJETO,
            "koszt_od_razu",
            True,
            date(2026, 5, 1),
            None,
        ),
        (_kwalifikacja(wartosc_poczatkowa=Decimal(10000), koszt_od_razu=False), PRZYJETO, "amortyzacja", True, None, None),
        (_kwalifikacja(wartosc_poczatkowa=Decimal(10001)), PRZYJETO, "amortyzacja", True, None, None),
        (_kwalifikacja(okres_uzywania_miesiecy=12), PRZYJETO, "koszt_do_roku", False, date(2026, 5, 1), None),
        (_kwalifikacja(okres_uzywania_miesiecy=13), PRZYJETO, "amortyzacja", True, None, None),
        (
            _kwalifikacja(okres_uzywania_miesiecy=11, wartosc_poczatkowa=Decimal(10000)),
            PRZYJETO,
            "koszt_od_razu",
            False,
            date(2026, 5, 1),
            None,
        ),
        (
            _kwalifikacja(okres_uzywania_miesiecy=6, bez_wzgledu_na_okres=True),
            PRZYJETO,
            "amortyzacja",
            True,
            None,
            None,
        ),
        (_kwalifikacja(nabyte_od_innego=True), PRZYJETO, "amortyzacja", True, None, None),
        (_kwalifikacja(data_wprowadzenia=date(2026, 5, 31)), PRZYJETO, "amortyzacja", True, None, False),
        (_kwalifikacja(data_wprowadzenia=date(2026, 6, 1)), PRZYJETO, "amortyzacja", True, None, True),
        (_kwalifikacja(data_wprowadzenia=date(2026, 5, 30)), PRZYJETO, "amortyzacja", True, None, False),
        (_kwalifikacja(data_przyjecia=date(2025, 1, 17)), date(2025, 1, 17), "amortyzacja", True, None, None),
    ],
)
def test_kwalifikacja_przyklady(
    dane: DaneKwalifikacjiCit,
    na_dzien: date,
    tryb: str,
    ponad_rok: bool | None,
    miesiac_kosztu: date | None,
    ujawnienie: bool | None,
) -> None:
    o = _licz(WYBOR_KWALIFIKACJA, dane, na_dzien)
    assert _ustalenie(o, "tryb") == tryb
    if ponad_rok is not None:
        assert _ustalenie(o, "ponad_rok") is ponad_rok
    if miesiac_kosztu is not None:
        assert _ustalenie(o, "miesiac_kosztu") == miesiac_kosztu
    if ujawnienie is not None:
        assert _ustalenie(o, "ujawnienie") is ujawnienie


@pytest.mark.parametrize(
    ("dane", "kod_odmowy", "pole"),
    [
        (_kwalifikacja(wartosc_poczatkowa=Decimal(9999)), "cit.kwalifikacja_brak_wyboru", "koszt_od_razu"),
        (_kwalifikacja(nabyte_od_innego=False), "cit.kwalifikacja_prawo_wlasne", "nabyte_od_innego"),
    ],
)
def test_kwalifikacja_odmowy(dane: DaneKwalifikacjiCit, kod_odmowy: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_KWALIFIKACJA, dane, PRZYJETO)
    assert blad.value.kod == kod_odmowy
    assert blad.value.pole == pole


def test_kwalifikacja_sprzed_poczatku_tabeli_to_brak_reguly() -> None:
    # Przykład 016: przyjęto 16.01.2025, przed 17.01.2025 nie ma reguły.
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_KWALIFIKACJA, _kwalifikacja(data_przyjecia=date(2025, 1, 16)), date(2025, 1, 16))
    assert blad.value.kod == "przepisy.brak_reguly"


# Wartość początkowa, przykłady 001 do 014 kroku N09-3-15.
@pytest.mark.parametrize(
    ("dane", "oczekiwana"),
    [
        (
            _wartosc(
                SposobNabyciaCit.KUPNO,
                cena_nabycia=Decimal(20000),
                vat_nieodliczony=Decimal(4600),
                koszty_zakupu=Decimal(400),
                roznice_kursowe=Decimal(-100),
            ),
            Decimal(24900),
        ),
        (
            _wartosc(
                SposobNabyciaCit.CZESCIOWO_ODPLATNIE,
                cena_nabycia=Decimal(6000),
                koszty_zakupu=Decimal(200),
                przychod_czesciowy=Decimal(4000),
            ),
            Decimal(10200),
        ),
        (
            _wartosc(SposobNabyciaCit.WYTWORZENIE, koszt_wytworzenia=Decimal(50000), roznice_kursowe=Decimal(250)),
            Decimal(50250),
        ),
        (
            _wartosc(
                SposobNabyciaCit.SPADEK_DAROWIZNA,
                wartosc_rynkowa=Decimal(30000),
                wartosc_z_umowy=Decimal(25000),
                montaz=Decimal(1000),
            ),
            Decimal(26000),
        ),
        (
            _wartosc(
                SposobNabyciaCit.SPADEK_DAROWIZNA,
                wartosc_rynkowa=Decimal(30000),
                wartosc_z_umowy=Decimal(30001),
                montaz=Decimal(1000),
            ),
            Decimal(31000),
        ),
        (
            _wartosc(
                SposobNabyciaCit.SPADEK_DAROWIZNA,
                wartosc_rynkowa=Decimal(30000),
                wartosc_z_umowy=None,
                montaz=Decimal(1000),
            ),
            Decimal(31000),
        ),
        (
            _wartosc(SposobNabyciaCit.WKLAD, wartosc_ustalona=Decimal(40000), wartosc_rynkowa=Decimal(40000)),
            Decimal(40000),
        ),
        (
            _wartosc(SposobNabyciaCit.LIKWIDACJA, wartosc_ustalona=Decimal(39999), wartosc_rynkowa=Decimal(40000)),
            Decimal(39999),
        ),
        (_wartosc(SposobNabyciaCit.KONTYNUACJA, wartosc_ustalona=Decimal(80000)), Decimal(80000)),
    ],
)
def test_wartosc_poczatkowa_przyklady(dane: DaneWartosciCit, oczekiwana: Decimal) -> None:
    o = _licz(WYBOR_WARTOSC, dane, PRZYJETO)
    assert _wynik(o, "wartosc_poczatkowa") == oczekiwana


@pytest.mark.parametrize(
    ("dane", "kod_odmowy", "pole"),
    [
        (
            _wartosc(SposobNabyciaCit.WKLAD, wartosc_ustalona=Decimal(40001), wartosc_rynkowa=Decimal(40000)),
            "cit.wartosc_ponad_rynkowa",
            "wartosc_ustalona",
        ),
        (_wartosc(SposobNabyciaCit.WYTWORZENIE, koszt_wytworzenia=None), "cit.wartosc_brak_danych", "koszt_wytworzenia"),
        (
            _wartosc(SposobNabyciaCit.SPADEK_DAROWIZNA, wartosc_rynkowa=None),
            "cit.wartosc_brak_danych",
            "wartosc_rynkowa",
        ),
        (
            _wartosc(SposobNabyciaCit.CZESCIOWO_ODPLATNIE, przychod_czesciowy=None),
            "cit.wartosc_brak_danych",
            "przychod_czesciowy",
        ),
        (
            _wartosc(SposobNabyciaCit.KONTYNUACJA, wartosc_ustalona=None),
            "cit.wartosc_brak_danych",
            "wartosc_ustalona",
        ),
    ],
)
def test_wartosc_poczatkowa_odmowy(dane: DaneWartosciCit, kod_odmowy: str, pole: str) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_WARTOSC, dane, PRZYJETO)
    assert blad.value.kod == kod_odmowy
    assert blad.value.pole == pole


# Ulepszenie, przykłady 001 do 010 kroku N09-3-15.
@pytest.mark.parametrize(
    ("dane", "zwiekszenie", "koszt_biezacy", "koszt_do_cofniecia"),
    [
        (_ulepszenie("10000", "0", True), Decimal(0), Decimal(10000), Decimal(0)),
        (_ulepszenie("10001", "0", True), Decimal(10001), Decimal(0), Decimal(0)),
        (_ulepszenie("9999", "0", True), Decimal(0), Decimal(9999), Decimal(0)),
        (_ulepszenie("5000", "6000", True), Decimal(11000), Decimal(0), Decimal(6000)),
        (_ulepszenie("500", "12000", True), Decimal(500), Decimal(0), Decimal(0)),
        (_ulepszenie("11000", "0", True, ("10000",)), Decimal(11000), Decimal(10000), Decimal(0)),
        (_ulepszenie("11000", "0", True, ("10001",)), Decimal(21001), Decimal(0), Decimal(0)),
        (_ulepszenie("11000", "0", False), Decimal(0), Decimal(11000), Decimal(0)),
        (_ulepszenie("11000", "0", True, ("9999",)), Decimal(11000), Decimal(9999), Decimal(0)),
    ],
)
def test_ulepszenie_przyklady(
    dane: DaneUlepszeniaCit,
    zwiekszenie: Decimal,
    koszt_biezacy: Decimal,
    koszt_do_cofniecia: Decimal,
) -> None:
    o = _licz(WYBOR_ULEPSZENIE, dane, ULEPSZENIE_NA_DZIEN)
    assert _wynik(o, "zwiekszenie") == zwiekszenie
    assert _wynik(o, "koszt_biezacy") == koszt_biezacy
    assert _wynik(o, "koszt_do_cofniecia") == koszt_do_cofniecia


def test_ulepszenie_brak_odpowiedzi() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_ULEPSZENIE, _ulepszenie("11000", "0", None), ULEPSZENIE_NA_DZIEN)
    assert blad.value.kod == "cit.ulepszenie_brak_odpowiedzi"
    assert blad.value.pole == "wzrost_wartosci_uzytkowej"


@pytest.fixture
def k(tmp_path: Path) -> Iterator[Kontekst]:
    conn: sqlite3.Connection = baza_testowa(tmp_path / "wartosc.sqlite")
    firma = Firma(
        id="spolka-wartosc",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=wczytaj_przepisy(),
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    yield kontekst
    conn.close()


def test_wartosc_i_kwalifikacja_uslugi(k: Kontekst) -> None:
    # Przykład z kroku: KUPNO 9 000 zł i VAT nieodliczony 2 070 zł. Wpisana w kwalifikacji kwota 9 000 jest pomijana.
    dane = DanePrzyjeciaCit(
        wartosc=_wartosc(SposobNabyciaCit.KUPNO, cena_nabycia=Decimal(9000), vat_nieodliczony=Decimal(2070)),
        kwalifikacja=_kwalifikacja(wartosc_poczatkowa=Decimal(9000), koszt_od_razu=True),
    )
    wartosc, kwalifikacja = usluga_amortyzacja.wartosc_i_kwalifikacja(k, dane)
    assert _wynik(wartosc, "wartosc_poczatkowa") == Decimal(11070)
    assert _ustalenie(kwalifikacja, "tryb") == "amortyzacja"


def test_operacja_wartosc_sprawdz_zwraca_wynik(k: Kontekst) -> None:
    operacja = next(o for o in OPERACJE_AMORTYZACJA if o.klucz == "cit.wartosc_poczatkowa_sprawdz")
    polecenie = PolecenieWartosciPoczatkowej(
        sposob=SposobNabyciaCit.KUPNO,
        cena_nabycia=Decimal(9000),
        vat_nieodliczony=Decimal(2070),
        koszty_zakupu=Decimal(0),
        roznice_kursowe=Decimal(0),
        montaz=Decimal(0),
        koszt_wytworzenia=None,
        wartosc_rynkowa=None,
        wartosc_z_umowy=None,
        wartosc_ustalona=None,
        przychod_czesciowy=None,
        grunt_lub_mieszkanie_lub_sztuka=False,
        okres_uzywania_miesiecy=24,
        bez_wzgledu_na_okres=False,
        nabyte_od_innego=None,
        data_przyjecia=PRZYJETO,
        data_wprowadzenia=None,
        koszt_od_razu=True,
    )
    wartosc, kwalifikacja = operacja.wykonaj(k, polecenie)
    assert _wynik(wartosc, "wartosc_poczatkowa") == Decimal(11070)
    assert _ustalenie(kwalifikacja, "tryb") == "amortyzacja"
