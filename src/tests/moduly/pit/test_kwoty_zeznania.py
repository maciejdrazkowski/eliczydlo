"""Kwoty dodatkowe zeznania: przykłady 3-01 do 3-16b z opisu kroku N01-2-3 na bazie SQLite i w regułach.

Wartości oczekiwane są przepisane z przykładów, nie policzone funkcjami, które testujemy. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import fields, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit.dane_kwoty_zeznania import (
    CofnijKwoteZeznania,
    DaneDarowizny,
    DaneZwrotow,
    KwotaZeznania,
    RodzajKwotyZeznania,
    ZapiszKwoteZeznania,
)
from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny
from eliczydlo.moduly.pit.operacje_kwoty_zeznania import OPERACJE_KWOTY_ZEZNANIA
from eliczydlo.moduly.pit.reguly_kwoty_zeznania import DAROWIZNA_LINIOWEGO, DOLICZENIE_ZWROTOW
from eliczydlo.moduly.pit.usluga_kwoty_zeznania import (
    cofnij_kwote_zeznania,
    dostepnosc_kwot_zeznania,
    kwoty_zeznania,
    zapisz_kwote_zeznania,
)
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, wspolnicy, zapisz_osobe
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat, Wspolnik
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.wybor import Stan
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

ROK = 2026
DZIEN = date(2026, 12, 31)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)
PESEL_ANNY = "85030700009"
PESEL_BEATY = "44051401458"

JDG_SKALA = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)
JDG_LINIOWY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.LINIOWY, vat=StatusVat.ZWOLNIONY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY
)
RYCZALT = Cechy(forma=Forma.JDG, ksiega=Ksiega.EWIDENCJA_RYCZALTU, opodatkowanie=Opodatkowanie.RYCZALT, vat=StatusVat.ZWOLNIONY)
CIT = Cechy(forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT, vat=StatusVat.CZYNNY)
CIT_ESTONSKI = Cechy(
    forma=Forma.SPOLKA_ZOO, ksiega=Ksiega.KSIEGI_RACHUNKOWE, opodatkowanie=Opodatkowanie.CIT_ESTONSKI, vat=StatusVat.CZYNNY
)


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "kwoty-zeznania.sqlite")
    yield polaczenie
    polaczenie.close()


def _w_firmie(k: Kontekst, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(k, firma=firma)


def _odswiez(k: Kontekst) -> Kontekst:
    """Firma wczytuje wspólników z bazy, tak jak przy każdym poleceniu programu."""
    wiersze = k.conn.execute(
        'SELECT id, nazwa, udzial_licznik, udzial_mianownik, forma, od, "do" FROM wspolnik ORDER BY id'
    ).fetchall()
    wspolnicy_firmy = tuple(
        Wspolnik(
            id=str(wid),
            nazwa=nazwa,
            udzial_licznik=licznik,
            udzial_mianownik=mianownik,
            opodatkowanie=Opodatkowanie[forma],
            okno=Okno(date.fromisoformat(od), None if do is None else date.fromisoformat(do)),
        )
        for wid, nazwa, licznik, mianownik, forma, od, do in wiersze
    )
    return replace(k, firma=replace(k.firma, wspolnicy=wspolnicy_firmy))


def _osoba(k: Kontekst, imie: str, pesel: str) -> int:
    return zapisz_osobe(
        k,
        ZapiszOsobe(
            id=None,
            imie=imie,
            nazwisko="Testowa",
            pesel=pesel,
            data_urodzenia=None,
            kobieta=None,
            nip=None,
            rola=Rola.WSPOLNIK,
            adres=BRAK_ADRESU,
            kod_urzedu_skarbowego=None,
        ),
    )


def _udzial(osoba_id: int, licznik: int, mianownik: int) -> UdzialWspolnika:
    return UdzialWspolnika(osoba_id=osoba_id, licznik=licznik, mianownik=mianownik, forma=Opodatkowanie.SKALA)


def _spolka(conn: sqlite3.Connection) -> tuple[Kontekst, int, int]:
    """Spółka cywilna z dwiema osobami po 1/2 od 2000 roku."""
    k = _w_firmie(kontekst_testowy(conn), SPOLKA_CYWILNA)
    anna = _osoba(k, "Anna", PESEL_ANNY)
    beata = _osoba(k, "Beata", PESEL_BEATY)
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2000, 1, 1), wspolnicy=(_udzial(anna, 1, 2), _udzial(beata, 1, 2))),
    )
    return _odswiez(k), anna, beata


def _wspolnik_id(k: Kontekst, osoba_id: int, dzien: date) -> str:
    for wiersz in wspolnicy(k, dzien):
        if wiersz.osoba_id == osoba_id:
            return wiersz.id
    raise AssertionError("Na ten dzień nie ma wspólnika tej osoby.")


def _zapisz(
    k: Kontekst,
    rodzaj: RodzajKwotyZeznania,
    kwota: str,
    *,
    kraj: str | None = None,
    wspolnik_id: str | None = None,
) -> KwotaZeznania:
    return zapisz_kwote_zeznania(
        k,
        ZapiszKwoteZeznania(
            rok=ROK,
            wspolnik_id=wspolnik_id,
            rodzaj=rodzaj,
            kraj=kraj,
            kwota=Decimal(kwota),
        ),
    )


# Przykład 3-01 do 3-03: darowizna do 6 % dochodu po stracie 100 000, bez zaokrągleń.
@pytest.mark.parametrize(
    ("darowizna", "odliczenie"),
    [("5999.99", "5999.99"), ("6000", "6000"), ("6000.01", "6000")],
)
def test_darowizna_do_6_procent_dochodu(przepisy: Przepisy, darowizna: str, odliczenie: str) -> None:
    wynik = policz(
        DAROWIZNA_LINIOWEGO,
        DaneDarowizny(kwota=Decimal(darowizna), dochod_po_stracie=Decimal("100000")),
        cechy=JDG_LINIOWY,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )
    assert wynik.kwota("odliczenie").wartosc == Decimal(odliczenie)


# Przykład 3-04: dochód zero daje limit zero, więc darowizna 500 nie odlicza się.
def test_dochod_zero_daje_zero(przepisy: Przepisy) -> None:
    wynik = policz(
        DAROWIZNA_LINIOWEGO,
        DaneDarowizny(kwota=Decimal("500"), dochod_po_stracie=Decimal("0")),
        cechy=JDG_LINIOWY,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )
    assert wynik.kwota("odliczenie").wartosc == Decimal("0")


# Przy stracie nie ma limitu darowizn, więc ujemny dochód nie daje ujemnego odliczenia.
def test_strata_daje_limit_zero(przepisy: Przepisy) -> None:
    wynik = policz(
        DAROWIZNA_LINIOWEGO,
        DaneDarowizny(kwota=Decimal("500"), dochod_po_stracie=Decimal("-5000")),
        cechy=JDG_LINIOWY,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )
    assert wynik.kwota("odliczenie").wartosc == Decimal("0")


# Przykład 3-05: zwrot odliczonych kwot trafia do dochodu i podatku roku zwrotu.
def test_zwrot_odliczonych_kwot_wchodzi_do_roku_zwrotu(przepisy: Przepisy) -> None:
    wynik = policz(
        DOLICZENIE_ZWROTOW,
        DaneZwrotow(od_dochodu=Decimal("1200"), od_podatku=Decimal("300")),
        cechy=JDG_SKALA,
        na_dzien=DZIEN,
        przepisy=przepisy,
    )
    assert wynik.kwota("do_dochodu").wartosc == Decimal("1200")
    assert wynik.kwota("do_podatku").wartosc == Decimal("300")


# Przykład 3-06: dochód i podatek z tego samego kraju dają jeden wpis kraju.
def test_dochod_i_podatek_z_kraju_daja_jeden_wpis(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_DOCHOD, "40000", kraj="DE")
    _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_PODATEK, "5000", kraj="DE")
    assert kwoty_zeznania(k, ROK, None).kraje == (
        PodatekZagraniczny(kraj="DE", dochod=Decimal("40000"), podatek=Decimal("5000")),
    )


# Przykład 3-07: dochód z zagranicy bez kraju odmawia.
def test_dochod_zagraniczny_bez_kraju_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_DOCHOD, "40000")
    assert blad.value.kod == "pit.zeznanie_kwota_brak_kraju"


# Przykład 3-08: darowizna z podanym krajem odmawia, bo kraj dotyczy tylko zagranicy.
def test_darowizna_z_krajem_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "1000", kraj="DE")
    assert blad.value.kod == "pit.zeznanie_kwota_zbedny_kraj"


# Przykład 3-09 i 3-09b: zero odmawia, a jeden grosz przechodzi.
def test_kwota_zero_odmawia_a_grosz_przechodzi(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "0")
    assert blad.value.kod == "pit.zeznanie_kwota_ujemna"
    _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "0.01")
    assert kwoty_zeznania(k, ROK, None).darowizna == Decimal("0.01")


# Przykład 3-10: drugi czynny wpis tego samego rodzaju za ten rok odrzuca baza, a usługa podaje odmowę.
def test_drugi_taki_sam_wpis_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "1000")
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "1000")
    assert blad.value.kod == "pit.zeznanie_kwota_jest"


# Przykład 3-11: cofnięcie podatku z kraju i nowy wpis 4000 zastępują poprzednią kwotę.
def test_cofniecie_podatku_i_nowy_wpis(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_DOCHOD, "40000", kraj="DE")
    podatek = _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_PODATEK, "5000", kraj="DE")
    cofnij_kwote_zeznania(k, CofnijKwoteZeznania(kwota_id=podatek.id, powod="Pomyłka w podatku."))
    _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_PODATEK, "4000", kraj="DE")
    assert kwoty_zeznania(k, ROK, None).kraje == (
        PodatekZagraniczny(kraj="DE", dochod=Decimal("40000"), podatek=Decimal("4000")),
    )


# Przykład 3-12: podatek z kraju bez dochodu z tego kraju odmawia przy odczycie zeznania.
def test_podatek_bez_dochodu_odmawia(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, RodzajKwotyZeznania.ZAGRANICA_PODATEK, "1000", kraj="FR")
    with pytest.raises(Odmowa) as blad:
        kwoty_zeznania(k, ROK, None)
    assert blad.value.kod == "pit.zagranica_podatek_bez_dochodu"


# Przykład 3-13: dochód zwolniony zmienia podatek tylko na skali, więc na liniowym odmawia.
def test_zwolniony_dochod_tylko_na_skali(conn: sqlite3.Connection) -> None:
    liniowy = _w_firmie(kontekst_testowy(conn), JDG_LINIOWY)
    with pytest.raises(Odmowa) as blad:
        _zapisz(liniowy, RodzajKwotyZeznania.ZAGRANICA_ZWOLNIONY, "1000", kraj="DE")
    assert blad.value.kod == "pit.zagranica_zwolniony_tylko_skala"
    skala = kontekst_testowy(conn)
    _zapisz(skala, RodzajKwotyZeznania.ZAGRANICA_ZWOLNIONY, "1000", kraj="DE")
    assert kwoty_zeznania(skala, ROK, None).zwolnione == (
        PodatekZagraniczny(kraj="DE", dochod=Decimal("1000"), podatek=Decimal("0")),
    )


# Przykład 3-14: darowizna każdego wspólnika jest tylko jego.
def test_darowizna_kazdego_wspolnika_jest_jego(conn: sqlite3.Connection) -> None:
    k, anna, beata = _spolka(conn)
    id_anny = _wspolnik_id(k, anna, DZIEN)
    id_beaty = _wspolnik_id(k, beata, DZIEN)
    _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "1000", wspolnik_id=id_anny)
    _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "2000", wspolnik_id=id_beaty)
    assert kwoty_zeznania(k, ROK, id_anny).darowizna == Decimal("1000")
    assert kwoty_zeznania(k, ROK, id_beaty).darowizna == Decimal("2000")


# Przykład 3-15: po zmianie udziału wspólnik ma nowy numer, a wpis zapisany pod starym widać pod nowym.
def test_po_zmianie_udzialu_wpis_widac_pod_nowym_numerem(conn: sqlite3.Connection) -> None:
    k, anna, beata = _spolka(conn)
    stary = _wspolnik_id(k, anna, date(2026, 1, 1))
    _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "1000", wspolnik_id=stary)
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(od=date(2026, 7, 1), wspolnicy=(_udzial(anna, 1, 4), _udzial(beata, 3, 4))),
    )
    k = _odswiez(k)
    nowy = _wspolnik_id(k, anna, DZIEN)
    assert nowy != stary
    assert kwoty_zeznania(k, ROK, nowy).darowizna == Decimal("1000")


# Przykład 3-16: zero na składce podatnika to odpowiedź, a kwota małżonka jest osobna.
def test_zdrowotna_zero_i_kwota_malzonka(conn: sqlite3.Connection) -> None:
    k = kontekst_testowy(conn)
    _zapisz(k, RodzajKwotyZeznania.ZDROWOTNA_PODATNIKA, "0")
    _zapisz(k, RodzajKwotyZeznania.ZDROWOTNA_MALZONKA, "4000")
    wynik = kwoty_zeznania(k, ROK, None)
    assert wynik.zdrowotna_podatnika == Decimal("0")
    assert wynik.zdrowotna_malzonka == Decimal("4000")


# Przykład 3-16b: bez wpisu składka jest None, a nie zero.
def test_zdrowotna_bez_wpisu_to_none(conn: sqlite3.Connection) -> None:
    wynik = kwoty_zeznania(kontekst_testowy(conn), ROK, None)
    assert wynik.zdrowotna_podatnika is None
    assert wynik.zdrowotna_malzonka is None


# Składka zdrowotna przy liniowym, ryczałcie i CIT odmawia, bo zapisana kwota nie wpłynęłaby na żaden wynik.
@pytest.mark.parametrize("cechy", [JDG_LINIOWY, RYCZALT, CIT, CIT_ESTONSKI])
def test_zdrowotna_przy_tej_formie_odmawia_i_nic_nie_zapisuje(conn: sqlite3.Connection, cechy: Cechy) -> None:
    k = _w_firmie(kontekst_testowy(conn), cechy)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajKwotyZeznania.ZDROWOTNA_PODATNIKA, "4000")
    assert blad.value.kod == "pit.zeznanie_kwota_zdrowotna_bez_uzycia"
    assert blad.value.pole == "rodzaj"
    assert kwoty_zeznania(k, ROK, None).zdrowotna_podatnika is None


# Darowizna na kształcenie zawodowe przy skali odmawia, bo skala jej nie odlicza w tej pozycji. Przypadek z uwagi: skala, 5 000 zł.
def test_darowizna_zawodowa_przy_skali_odmawia_i_nic_nie_zapisuje(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), JDG_SKALA)
    with pytest.raises(Odmowa) as blad:
        _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "5000")
    assert blad.value.kod == "pit.darowizna_zawodowa_tylko_liniowy"
    assert blad.value.pole == "rodzaj"
    assert kwoty_zeznania(k, ROK, None).darowizna == Decimal(0)


# Przy liniowym darowizna na kształcenie zawodowe zostaje wpisana i wchodzi do odliczenia.
def test_darowizna_zawodowa_przy_liniowym_zostaje(conn: sqlite3.Connection) -> None:
    k = _w_firmie(kontekst_testowy(conn), JDG_LINIOWY)
    _zapisz(k, RodzajKwotyZeznania.DAROWIZNA_ZAWODOWA, "10000")
    assert kwoty_zeznania(k, ROK, None).darowizna == Decimal("10000")


# Kwoty zeznania są dla firm z PIT, więc spółka płacąca CIT dostaje odmowę przy operacjach kwot.
@pytest.mark.parametrize("cechy", [JDG_SKALA, JDG_LINIOWY, SPOLKA_CYWILNA])
def test_kwoty_zeznania_pokazuja_sie_firmom_z_pit(conn: sqlite3.Connection, cechy: Cechy) -> None:
    k = _w_firmie(kontekst_testowy(conn), cechy)
    assert dostepnosc_kwot_zeznania(k, DZIEN).stan is Stan.LICZY


@pytest.mark.parametrize("cechy", [CIT, CIT_ESTONSKI])
def test_kwoty_zeznania_nie_pokazuja_sie_firmie_z_cit(conn: sqlite3.Connection, cechy: Cechy) -> None:
    k = _w_firmie(kontekst_testowy(conn), cechy)
    wynik = dostepnosc_kwot_zeznania(k, DZIEN)
    assert wynik.stan is Stan.NIE_DOTYCZY
    assert wynik.odmowa is not None
    assert wynik.odmowa.kod == "pit.zeznanie_kwoty_nie_dotycza"


def test_operacje_kwot_zeznania_maja_dostepnosc_formy() -> None:
    klucze = {operacja.klucz: operacja for operacja in OPERACJE_KWOTY_ZEZNANIA}
    assert klucze["pit.zeznanie_kwota_zapisz"].dostepnosc is dostepnosc_kwot_zeznania
    assert klucze["pit.zeznanie_kwoty"].dostepnosc is dostepnosc_kwot_zeznania


# Źródło kwoty ustala program, więc nie ma go ani w poleceniu, ani w opcjach CLI i formularza.
def test_zrodlo_nie_jest_polem_zapisu() -> None:
    assert "zrodlo" not in {pole.name for pole in fields(ZapiszKwoteZeznania)}
    zapis = next(operacja for operacja in OPERACJE_KWOTY_ZEZNANIA if operacja.klucz == "pit.zeznanie_kwota_zapisz")
    assert "zrodlo" not in {pole.nazwa for pole in zapis.pola}
