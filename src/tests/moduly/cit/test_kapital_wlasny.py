"""Koszt dopłat i zatrzymanego zysku CIT, art. 15cb: przykłady reguł KK i ZW, usługa na bazie z migracjami, operacje.

Oczekiwane wartości są przepisane z przykładów kroku N09-3-6 (`N09-cit-3z4.przyklady.md`), bez poprawek.
Stopa referencyjna w przykładach to 4 %, a dodatek z ustawy to 1 punkt, razem 5 %.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import baza_kapital_wlasny, baza_roznice, usluga_rok
from eliczydlo.moduly.cit import usluga_kapital_wlasny as usluga
from eliczydlo.moduly.cit.dane import OpiszRok, RodzajPodatnika, RodzajRoku
from eliczydlo.moduly.cit.dane_kapital_wlasny import (
    CofnijWklad,
    DaneKosztuKapitalu,
    DaneZwrotuDoplaty,
    DodajWklad,
    RodzajKapitalu,
    UjmijKosztKapitalu,
    WkladKapitalu,
    ZwrocDoplate,
)
from eliczydlo.moduly.cit.dane_roznice import RodzajRoznicy
from eliczydlo.moduly.cit.operacje_kapital_wlasny import OPERACJE_KAPITAL_WLASNY
from eliczydlo.moduly.cit.reguly_kapital_wlasny import WYBOR_KOSZTU, WYBOR_ZWROTU
from eliczydlo.moduly.ksiegi import usluga as ksiegi_usluga
from eliczydlo.moduly.ksiegi.dane_okres import OtworzOkres, RodzajOkresu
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
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
_NA_DZIEN = date(2026, 12, 31)
_STOPA = Decimal("0.04")
PRZEPISY = wczytaj_przepisy()


def _licz[D](wybor: Wybor[D], dane: D, na_dzien: date = _NA_DZIEN) -> Obliczenie:
    return policz(wybor, dane, cechy=SPOLKA_CIT, na_dzien=na_dzien, przepisy=PRZEPISY)


def _wklad(
    id_: int,
    rodzaj: RodzajKapitalu,
    kwota: str,
    *,
    straty: bool = False,
    bez_uzasadnienia: bool = False,
) -> WkladKapitalu:
    return WkladKapitalu(
        id=id_,
        rodzaj=rodzaj,
        kwota=Decimal(kwota),
        rok_od=date(2026, 1, 1),
        rok_do=date(2026, 12, 31),
        na_pokrycie_straty=straty,
        bez_uzasadnienia=bez_uzasadnienia,
    )


# KK-001 do KK-009: koszt roku z wkładów. Każdy wiersz tabeli z opisu to osobny przypadek.
@pytest.mark.parametrize(
    ("numery", "wklady", "oczekiwany"),
    [
        pytest.param((1,), (_wklad(1, RodzajKapitalu.DOPLATA, "1000000.00"),), "50000.00", id="KK-001"),
        pytest.param((3,), (_wklad(1, RodzajKapitalu.DOPLATA, "5000000.00"),), "250000.00", id="KK-002"),
        pytest.param((3,), (_wklad(1, RodzajKapitalu.DOPLATA, "4999980.00"),), "249999.00", id="KK-004"),
        pytest.param((4,), (_wklad(1, RodzajKapitalu.DOPLATA, "1000000.00"),), "0.00", id="KK-005"),
        pytest.param(
            (1,),
            (_wklad(1, RodzajKapitalu.ZYSK_ZATRZYMANY, "1000000.00", straty=True),),
            "0.00",
            id="KK-006",
        ),
        pytest.param(
            (1, 1),
            (
                _wklad(1, RodzajKapitalu.DOPLATA, "1000000.00"),
                _wklad(2, RodzajKapitalu.ZYSK_ZATRZYMANY, "500000.00"),
            ),
            "75000.00",
            id="KK-007",
        ),
        pytest.param(
            (1,),
            (_wklad(1, RodzajKapitalu.DOPLATA, "1000000.00", bez_uzasadnienia=True),),
            "0.00",
            id="KK-009",
        ),
    ],
)
def test_kk_koszt_roku_z_wkladow(numery: tuple[int, ...], wklady: tuple[WkladKapitalu, ...], oczekiwany: str) -> None:
    wynik = _licz(WYBOR_KOSZTU, DaneKosztuKapitalu(numery, wklady, _STOPA))
    assert wynik.kwota("koszt").wartosc == Decimal(oczekiwany)


# KK-003: iloczyn ponad limit 250 000 zł. Koszt zatrzymuje się na limicie.
def test_kk_03_iloczyn_ponad_limit_daje_limit() -> None:
    wklad = _wklad(1, RodzajKapitalu.DOPLATA, "5000020.00")
    wynik = _licz(WYBOR_KOSZTU, DaneKosztuKapitalu((1,), (wklad,), _STOPA))
    assert wynik.kwota("iloczyn").wartosc == Decimal("250001.00")
    assert wynik.kwota("koszt").wartosc == Decimal("250000.00")


# Dodatek z ustawy to 1 punkt procentowy, więc przy stopie 4 % razem wychodzi 5 %.
def test_kk_dodatek_z_ustawy_to_jeden_punkt() -> None:
    wynik = _licz(WYBOR_KOSZTU, DaneKosztuKapitalu((1,), (_wklad(1, RodzajKapitalu.DOPLATA, "1000000.00"),), _STOPA))
    assert wynik.kwota("stopa").wartosc == Decimal("0.05")


# ZW-001 do ZW-004: przychód ze zwrotu dopłaty albo zysku, granica 3 lat i ustalenie niejasności.
@pytest.mark.parametrize(
    ("rodzaj", "zwrocono", "dzien", "oczekiwany", "niejasne"),
    [
        pytest.param(RodzajKapitalu.DOPLATA, "1000000.00", date(2029, 12, 31), "100000.00", False, id="ZW-001"),
        pytest.param(RodzajKapitalu.DOPLATA, "1000000.00", date(2030, 1, 1), "0.00", False, id="ZW-002"),
        pytest.param(RodzajKapitalu.DOPLATA, "400000.00", date(2029, 12, 30), "40000.00", False, id="ZW-003"),
        pytest.param(RodzajKapitalu.ZYSK_ZATRZYMANY, "1000000.00", date(2028, 6, 1), "100000.00", True, id="ZW-004"),
    ],
)
def test_zw_przychod_ze_zwrotu(
    rodzaj: RodzajKapitalu, zwrocono: str, dzien: date, oczekiwany: str, niejasne: bool
) -> None:
    dane = DaneZwrotuDoplaty(
        rodzaj=rodzaj,
        kwota=Decimal("1000000.00"),
        zwrocono=Decimal(zwrocono),
        odliczone_koszty=Decimal("100000.00"),
        koniec_roku_wniesienia=date(2026, 12, 31),
        dzien_zwrotu=dzien,
    )
    wynik = _licz(WYBOR_ZWROTU, dane, dzien)
    assert wynik.kwota("przychod").wartosc == Decimal(oczekiwany)
    assert wynik.ustalenie("niejasne").wartosc is niejasne


# ZW-005: zwrot większy niż wniesiona kwota.
def test_zw_005_zwrot_wiekszy_niz_wklad_to_odmowa() -> None:
    dane = DaneZwrotuDoplaty(
        rodzaj=RodzajKapitalu.DOPLATA,
        kwota=Decimal("1000000.00"),
        zwrocono=Decimal("1000001.00"),
        odliczone_koszty=Decimal("100000.00"),
        koniec_roku_wniesienia=date(2026, 12, 31),
        dzien_zwrotu=date(2029, 12, 31),
    )
    with pytest.raises(Odmowa) as blad:
        _licz(WYBOR_ZWROTU, dane, date(2029, 12, 31))
    assert blad.value.kod == "cit.kapital_zwrot_ponad_kwote"
    assert blad.value.pole == "zwrocono"


# --- Usługa na bazie z migracjami ---


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "kapital.sqlite")
    yield polaczenie
    polaczenie.close()


def _otworz_rok(k: Kontekst, rok: int) -> None:
    ksiegi_usluga.otworz_okres(
        k,
        OtworzOkres(str(rok), date(rok, 1, 1), date(rok, 12, 31), RodzajOkresu.ZWYKLY, None, None),
    )
    usluga_rok.opisz_rok(
        k,
        OpiszRok(
            rok=date(rok, 6, 1),
            rodzaj_roku=RodzajRoku.ZWYKLY,
            rodzaj_podatnika=RodzajPodatnika.ZWYKLY,
            dzien_rozpoczecia=date(rok, 1, 1),
            numer_roku=1,
        ),
    )


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="spolka-kapital",
        nazwa="Spółka testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=SPOLKA_CIT),),
    )
    kontekst = replace(
        kontekst_testowy(conn),
        firma=firma,
        przepisy=PRZEPISY,
        zegar=Zegar(datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)),
    )
    for rok in range(2026, 2031):
        _otworz_rok(kontekst, rok)
    return kontekst


def _jdg(k: Kontekst) -> Kontekst:
    firma = Firma(
        id="jdg-kapital",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=JDG_KPIR),),
    )
    return replace(k, firma=firma)


def _dodaj(k: Kontekst, kwota: str, dzien: date, rodzaj: RodzajKapitalu = RodzajKapitalu.DOPLATA) -> int:
    wynik = usluga.dodaj_wklad(
        k,
        DodajWklad(
            rodzaj=rodzaj,
            kwota=Decimal(kwota),
            data_wplywu=dzien,
            na_pokrycie_straty=False,
            bez_uzasadnienia=False,
        ),
    )
    return wynik.id


def _kod_odmowy(wywolanie: Callable[[], object]) -> str:
    with pytest.raises(Odmowa) as blad:
        wywolanie()
    return blad.value.kod


def test_us_dodaj_i_cofnij_wklad(k: Kontekst, conn: sqlite3.Connection) -> None:
    wklad_id = _dodaj(k, "1000000.00", date(2026, 3, 10))
    assert len(baza_kapital_wlasny.czynne_wklady(conn)) == 1
    usluga.cofnij_wklad(k, CofnijWklad(wklad_id=wklad_id, powod="Pomyłka przy wpisie."))
    assert baza_kapital_wlasny.czynne_wklady(conn) == ()
    polecenie = CofnijWklad(wklad_id=wklad_id, powod="Drugi raz.")
    assert _kod_odmowy(lambda: usluga.cofnij_wklad(k, polecenie)) == "cit.kapital_wklad_nieznany"


def test_us_wklad_zero_to_odmowa(k: Kontekst) -> None:
    polecenie = DodajWklad(
        rodzaj=RodzajKapitalu.DOPLATA,
        kwota=Decimal("0"),
        data_wplywu=date(2026, 3, 10),
        na_pokrycie_straty=False,
        bez_uzasadnienia=False,
    )
    assert _kod_odmowy(lambda: usluga.dodaj_wklad(k, polecenie)) == "cit.kapital_kwota_zero"


def test_us_jdg_dostaje_odmowe_formy_na_kazdym_wejsciu(k: Kontekst) -> None:
    jdg = _jdg(k)
    wklad = DodajWklad(RodzajKapitalu.DOPLATA, Decimal("1000.00"), date(2026, 3, 10), False, False)
    zwrot = ZwrocDoplate(wklad_id=1, dzien_zwrotu=date(2029, 12, 31), zwrocono=Decimal("100.00"), przejecie=False)
    assert _kod_odmowy(lambda: usluga.dodaj_wklad(jdg, wklad)) == "cit.nie_podatnik"
    assert _kod_odmowy(lambda: usluga.ujmij_koszt_kapitalu(jdg, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))) == (
        "cit.nie_podatnik"
    )
    assert _kod_odmowy(lambda: usluga.zwroc_doplate(jdg, zwrot)) == "cit.nie_podatnik"


# US-08: brak stopy referencyjnej NBP przy ujęciu kosztu.
def test_us_08_brak_stopy_to_odmowa(k: Kontekst) -> None:
    polecenie = UjmijKosztKapitalu(rok_koniec=date(2026, 12, 31), stopa_referencyjna=None)
    assert _kod_odmowy(lambda: usluga.ujmij_koszt_kapitalu(k, polecenie)) == "cit.kapital_brak_stopy"


def test_us_koszt_roku_ujety_jako_roznica_spoza_ksiag(k: Kontekst, conn: sqlite3.Connection) -> None:
    _dodaj(k, "1000000.00", date(2026, 3, 10))
    wynik = usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    assert wynik.kwota == Decimal("50000.00")
    assert wynik.zastapiono is False
    koszt = baza_kapital_wlasny.koszt_roku(conn, date(2026, 12, 31))
    assert koszt is not None
    roznica = baza_roznice.wczytaj(conn, koszt.roznica_id)
    assert roznica is not None
    assert roznica.rodzaj is RodzajRoznicy.KOSZT_PODATKOWY_SPOZA_KSIAG
    assert roznica.kwota == Decimal("50000.00")
    assert roznica.kategoria is None


def test_us_wklad_po_roku_nie_wchodzi_do_kosztu(k: Kontekst) -> None:
    _dodaj(k, "1000000.00", date(2026, 3, 10))
    _dodaj(k, "9000000.00", date(2028, 3, 10))
    wynik = usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    assert wynik.kwota == Decimal("50000.00")


def test_us_ponowne_ujecie_roku_cofa_poprzednie(k: Kontekst, conn: sqlite3.Connection) -> None:
    _dodaj(k, "1000000.00", date(2026, 3, 10))
    pierwsze = usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    assert pierwsze.kwota == Decimal("50000.00")
    stare = baza_kapital_wlasny.koszt_roku(conn, date(2026, 12, 31))
    assert stare is not None
    drugie = usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), Decimal("0.09")))
    assert drugie.zastapiono is True
    assert drugie.kwota == Decimal("100000.00")
    stara_roznica = baza_roznice.wczytaj(conn, stare.roznica_id)
    assert stara_roznica is not None
    assert stara_roznica.cofnieta is True
    koszt = baza_kapital_wlasny.koszt_roku(conn, date(2026, 12, 31))
    assert koszt is not None
    assert koszt.kwota == Decimal("100000.00")


def test_us_zwrot_odlicza_koszt_proporcjonalnie(k: Kontekst) -> None:
    wklad_id = _dodaj(k, "1000000.00", date(2026, 3, 10))
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2027, 12, 31), _STOPA))
    wynik = usluga.zwroc_doplate(
        k,
        ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2029, 12, 30), zwrocono=Decimal("400000.00"), przejecie=False),
    )
    # Odliczono 50 000 zł w 2026 i 50 000 zł w 2027, razem 100 000 zł. Zwrot 40 % wkładu daje 40 % tej kwoty.
    assert wynik.przychod == Decimal("40000.00")
    assert wynik.niejasne is False


def test_us_zwrot_zysku_jest_niejasny(k: Kontekst) -> None:
    wklad_id = _dodaj(k, "1000000.00", date(2026, 3, 10), RodzajKapitalu.ZYSK_ZATRZYMANY)
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2027, 12, 31), _STOPA))
    wynik = usluga.zwroc_doplate(
        k,
        ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2028, 6, 1), zwrocono=Decimal("1000000.00"), przejecie=False),
    )
    assert wynik.przychod == Decimal("100000.00")
    assert wynik.niejasne is True


def test_us_zwrot_suma_nie_przekracza_wkladu(k: Kontekst) -> None:
    wklad_id = _dodaj(k, "1000000.00", date(2026, 3, 10))
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2027, 12, 31), _STOPA))
    usluga.zwroc_doplate(
        k,
        ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2029, 12, 30), zwrocono=Decimal("400000.00"), przejecie=False),
    )
    za_duzo = ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2029, 12, 30), zwrocono=Decimal("600001.00"), przejecie=False)
    assert _kod_odmowy(lambda: usluga.zwroc_doplate(k, za_duzo)) == "cit.kapital_zwrot_ponad_kwote"
    reszta = ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2029, 12, 30), zwrocono=Decimal("600000.00"), przejecie=False)
    wynik = usluga.zwroc_doplate(k, reszta)
    assert wynik.przychod == Decimal("60000.00")


def test_us_zwrot_po_3_latach_nie_daje_przychodu(k: Kontekst, conn: sqlite3.Connection) -> None:
    wklad_id = _dodaj(k, "1000000.00", date(2026, 3, 10))
    usluga.ujmij_koszt_kapitalu(k, UjmijKosztKapitalu(date(2026, 12, 31), _STOPA))
    wynik = usluga.zwroc_doplate(
        k,
        ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2030, 1, 1), zwrocono=Decimal("100.00"), przejecie=False),
    )
    assert wynik.przychod == Decimal("0")
    assert conn.execute("SELECT przychod_roznica_id FROM cit_zwrot_doplaty WHERE id = ?", (wynik.id,)).fetchone() == (None,)


def test_us_przejecie_to_odmowa(k: Kontekst) -> None:
    wklad_id = _dodaj(k, "1000000.00", date(2026, 3, 10))
    polecenie = ZwrocDoplate(wklad_id=wklad_id, dzien_zwrotu=date(2028, 1, 1), zwrocono=Decimal("100.00"), przejecie=True)
    assert _kod_odmowy(lambda: usluga.zwroc_doplate(k, polecenie)) == "cit.kapital_przejecie_nieobslugiwane"


def test_operacje_kapital_wlasny_maja_wlasciwe_skutki() -> None:
    skutki = {operacja.klucz: operacja.skutek.name for operacja in OPERACJE_KAPITAL_WLASNY}
    assert skutki == {
        "cit.wklad_kapitalu_dodaj": "ZAPIS",
        "cit.wklad_kapitalu_cofnij": "ZAPIS",
        "cit.koszt_kapitalu_ujmij": "ZAPIS",
        "cit.doplata_zwrot": "ZAPIS",
    }
