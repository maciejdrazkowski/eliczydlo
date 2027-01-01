"""Usługa pożyczek ze wspólnikiem: odmowy, wycofanie znika z listy i sum, jeden wpis dziennika na zapis, uwaga o ukrytym zysku."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.moduly.cit import usluga_pozyczki as usluga
from eliczydlo.moduly.cit.dane_pozyczki import (
    DodajPozyczke,
    KierunekPozyczki,
    PokazPozyczki,
    WycofajPozyczke,
    WynikPozyczki,
)
from eliczydlo.silnik.dziennik import wpisy_wiersza
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, firma_testowa, kontekst_testowy

WARSZAWA = ZoneInfo("Europe/Warsaw")
DZIS = datetime(2027, 4, 30, 12, 0, tzinfo=WARSZAWA)
# Początek tekstu uwagi; pełny tekst ma odsyłacz do operacji, którego test nie powtarza.
TEKST_UWAGI = "Ta pożyczka to ukryty zysk. Zapisz ją też w ryczałcie od dochodów spółek."

SPOLKA_CIT = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT, StatusVat.CZYNNY)
SPOLKA_CIT_ESTONSKI = Cechy(Forma.SPOLKA_ZOO, Ksiega.KSIEGI_RACHUNKOWE, Opodatkowanie.CIT_ESTONSKI, StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(Forma.SPOLKA_CYWILNA, Ksiega.KPIR, Opodatkowanie.U_WSPOLNIKOW, StatusVat.CZYNNY)
JDG = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)


def _firma(cechy: Cechy) -> Firma:
    return replace(firma_testowa(), okresy=(OkresCech(okno=Okno(od=date(2026, 1, 1), do=None), cechy=cechy),))


def _kontekst(conn: sqlite3.Connection, cechy: Cechy) -> Kontekst:
    return replace(kontekst_testowy(conn), zegar=Zegar(DZIS), firma=_firma(cechy))


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pozyczka.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return _kontekst(conn, SPOLKA_CIT)


def _dodaj(
    k: Kontekst,
    *,
    kierunek: KierunekPozyczki = KierunekPozyczki.DLA_WSPOLNIKA,
    wspolnik: str = "Jan Testowy",
    data: date = date(2027, 3, 15),
    kwota: Decimal = Decimal("5000.00"),
    oprocentowana: bool = True,
) -> WynikPozyczki:
    return usluga.dodaj_pozyczke(k, DodajPozyczke(kierunek, wspolnik, data, kwota, oprocentowana))


def test_zapis_oddaje_pozyczke_z_kwota_i_oprocentowaniem(k: Kontekst) -> None:
    pozyczka = _dodaj(k).pozyczka
    assert (pozyczka.kierunek, pozyczka.wspolnik_nazwa, pozyczka.kwota, pozyczka.oprocentowana) == (
        KierunekPozyczki.DLA_WSPOLNIKA,
        "Jan Testowy",
        Decimal("5000.00"),
        True,
    )


@pytest.mark.parametrize("cechy", [JDG, SPOLKA_CYWILNA], ids=["jdg", "spolka_cywilna"])
def test_jdg_i_spolka_cywilna_dostaja_odmowe_tylko_spolki(conn: sqlite3.Connection, cechy: Cechy) -> None:
    k = _kontekst(conn, cechy)
    with pytest.raises(Odmowa) as dodanie:
        _dodaj(k)
    assert (dodanie.value.kod, dodanie.value.pole) == ("cit.pozyczka_tylko_spolka", None)
    with pytest.raises(Odmowa) as lista:
        usluga.lista_pozyczek(k, PokazPozyczki(date(2027, 4, 30)))
    assert lista.value.kod == "cit.pozyczka_tylko_spolka"
    with pytest.raises(Odmowa) as wycofanie:
        usluga.wycofaj_pozyczke(k, WycofajPozyczke(1, "Pomyłka przy wpisie."))
    assert wycofanie.value.kod == "cit.pozyczka_tylko_spolka"


def test_brak_wspolnika_odmawia_z_polem(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _dodaj(k, wspolnik="   ")
    assert (blad.value.kod, blad.value.pole) == ("cit.pozyczka_brak_wspolnika", "wspolnik_nazwa")


@pytest.mark.parametrize(
    "kwota",
    [Decimal("0"), Decimal("-1.00"), Decimal("100.005")],
    ids=["zero", "ujemna", "ulamek_grosza"],
)
def test_kwota_zero_ujemna_lub_z_ulamkiem_grosza_odmawia(k: Kontekst, kwota: Decimal) -> None:
    with pytest.raises(Odmowa) as blad:
        _dodaj(k, kwota=kwota)
    assert (blad.value.kod, blad.value.pole) == ("cit.pozyczka_kwota", "kwota")


def test_data_z_przyszlosci_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        _dodaj(k, data=date(2027, 5, 1))
    assert (blad.value.kod, blad.value.pole) == ("cit.pozyczka_z_przyszlosci", "data")


def test_wycofanie_nieznanej_pozyczki_odmawia(k: Kontekst) -> None:
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_pozyczke(k, WycofajPozyczke(999, "Pomyłka przy wpisie."))
    assert (blad.value.kod, blad.value.pole) == ("cit.pozyczka_nieznana", "id")


def test_wycofanie_juz_wycofanej_pozyczki_odmawia_jak_nieznanej(k: Kontekst) -> None:
    numer = _dodaj(k).pozyczka.id
    usluga.wycofaj_pozyczke(k, WycofajPozyczke(numer, "Pomyłka przy wpisie."))
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_pozyczke(k, WycofajPozyczke(numer, "Drugi raz."))
    assert blad.value.kod == "cit.pozyczka_nieznana"


def test_wycofanie_bez_powodu_odmawia(k: Kontekst) -> None:
    numer = _dodaj(k).pozyczka.id
    with pytest.raises(Odmowa) as blad:
        usluga.wycofaj_pozyczke(k, WycofajPozyczke(numer, "   "))
    assert (blad.value.kod, blad.value.pole) == ("cit.pozyczka_brak_powodu", "powod")


def test_wycofana_pozyczka_znika_z_listy_i_sum(k: Kontekst) -> None:
    dla = _dodaj(k, kierunek=KierunekPozyczki.DLA_WSPOLNIKA, kwota=Decimal("5000.00")).pozyczka.id
    od = _dodaj(
        k,
        kierunek=KierunekPozyczki.OD_WSPOLNIKA,
        data=date(2027, 3, 20),
        kwota=Decimal("1200.50"),
    ).pozyczka.id
    przed = usluga.lista_pozyczek(k, PokazPozyczki(date(2027, 4, 30)))
    assert [wiersz.id for wiersz in przed.wiersze] == [dla, od]
    assert (przed.razem_dla, przed.razem_od) == (Decimal("5000.00"), Decimal("1200.50"))

    usluga.wycofaj_pozyczke(k, WycofajPozyczke(dla, "Spłacona w całości."))

    po = usluga.lista_pozyczek(k, PokazPozyczki(date(2027, 4, 30)))
    assert [wiersz.id for wiersz in po.wiersze] == [od]
    assert (po.razem_dla, po.razem_od) == (Decimal("0"), Decimal("1200.50"))
    assert [wiersz.id for wiersz in usluga.pozyczki_wspolnika(k, date(2027, 4, 30))] == [od]


def test_dziennik_ma_jeden_wpis_na_zapis(k: Kontekst) -> None:
    numer = _dodaj(k).pozyczka.id
    assert [wpis.operacja for wpis in wpisy_wiersza(k.conn, "pozyczka_wspolnika", numer)] == ["cit.pozyczka_dodaj"]

    usluga.wycofaj_pozyczke(k, WycofajPozyczke(numer, "Pomyłka przy wpisie."))

    wpisy = wpisy_wiersza(k.conn, "pozyczka_wspolnika", numer)
    assert [wpis.operacja for wpis in wpisy] == ["cit.pozyczka_dodaj", "cit.pozyczka_wycofaj"]
    assert wpisy[1].powod == "Pomyłka przy wpisie."


@pytest.mark.parametrize(
    ("kierunek", "cechy", "ma_uwage"),
    [
        (KierunekPozyczki.DLA_WSPOLNIKA, SPOLKA_CIT_ESTONSKI, True),
        (KierunekPozyczki.DLA_WSPOLNIKA, SPOLKA_CIT, False),
        (KierunekPozyczki.OD_WSPOLNIKA, SPOLKA_CIT_ESTONSKI, False),
        (KierunekPozyczki.OD_WSPOLNIKA, SPOLKA_CIT, False),
    ],
    ids=["dla_estonski", "dla_cit", "od_estonski", "od_cit"],
)
def test_uwaga_o_ukrytym_zysku_tylko_dla_wspolnika_w_cit_estonskim(
    conn: sqlite3.Connection, kierunek: KierunekPozyczki, cechy: Cechy, ma_uwage: bool
) -> None:
    k = _kontekst(conn, cechy)
    wynik = _dodaj(k, kierunek=kierunek)
    lista = usluga.lista_pozyczek(k, PokazPozyczki(date(2027, 4, 30)))
    oczekiwana = 1 if ma_uwage else 0
    assert len(wynik.uwagi) == oczekiwana
    assert len(lista.uwagi) == oczekiwana
    assert all(uwaga.startswith(TEKST_UWAGI) for uwaga in (*wynik.uwagi, *lista.uwagi))


def test_podglad_wycofania_pokazuje_wspolnika_date_i_kwote_bez_zmiany(k: Kontekst) -> None:
    pozyczka = _dodaj(k).pozyczka
    podglad = usluga.podglad_wycofaj_pozyczke(k, WycofajPozyczke(pozyczka.id, "Pomyłka przy wpisie."))
    assert (podglad.wspolnik_nazwa, podglad.data, podglad.kwota) == ("Jan Testowy", date(2027, 3, 15), Decimal("5000.00"))
    assert usluga.pozyczki_wspolnika(k, date(2027, 4, 30)) == (pozyczka,)


def test_przeniesiona_pozyczka_bez_cechy_oprocentowania_ma_none(k: Kontekst) -> None:
    k.conn.execute(
        "INSERT INTO pozyczka_wspolnika (kierunek, wspolnik_nazwa, data, kwota_gr, oprocentowana, utworzono) "
        "VALUES ('dla_wspolnika', 'Jan Testowy', '2027-01-10', 100000, NULL, '2027-01-10T00:00:00.000Z')"
    )
    wiersze = usluga.pozyczki_wspolnika(k, date(2027, 4, 30))
    assert [wiersz.oprocentowana for wiersz in wiersze] == [None]
