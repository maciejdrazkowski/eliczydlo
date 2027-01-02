"""Różnica kursowa i sprzedaż składnika w ewidencji ryczałtu (N02-1-25): przykłady F9 do F14, F28 i F29.

Oczekiwane wartości są przepisane z tabeli przykładów, a nie z kodu. Kursy i numery tabel są zmyślone, a reguły czyta
prawdziwy zbiór przepisów. Dzień programu to 15.07.2027, a wpisy są z maja i czerwca 2027 r., więc nie są z przyszłości.
Kwoty w bazie są w groszach, a w nawiasie przy teście podano złote.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.pit.dane_waluty import RodzajRoznicy, ZrodloKursu
from eliczydlo.moduly.ryczalt.dane import Punkt
from eliczydlo.moduly.ryczalt.dane_poprawki import PoprawPrzychod
from eliczydlo.moduly.ryczalt.dane_roznice import DodajRoznice, DodajZbycie
from eliczydlo.moduly.ryczalt.dane_skladniki import GrupaSkladnika, RodzajSkladnika
from eliczydlo.moduly.ryczalt.usluga import dodaj_roznice, dodaj_zbycie, popraw_przychod
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, OkresCech, Opodatkowanie, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.zegar import Zegar
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

PRZEPISY = wczytaj()
DZIEN_PROGRAMU = datetime(2027, 7, 15, 10, 0, tzinfo=UTC)
DATA_OPERACJI = date(2027, 5, 5)
SZEROKO = Okno(date(2026, 1, 1), None)
JDG_RYCZALT_ZWOLNIONY = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    baza = baza_testowa(tmp_path / "firma.sqlite")
    yield baza
    baza.close()


def _kontekst(conn: sqlite3.Connection) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=SZEROKO, cechy=JDG_RYCZALT_ZWOLNIONY),),
    )
    return replace(kontekst_testowy(conn), przepisy=PRZEPISY, firma=firma, zegar=Zegar(DZIEN_PROGRAMU))


def _roznica(
    *,
    kurs_zaplaty: str = "4.2500",
    rodzaj: RodzajRoznicy = RodzajRoznicy.PRZYCHOD,
    punkt: Punkt = Punkt.P5,
    powiazany: bool | None = None,
) -> DodajRoznice:
    # Kurs początkowy to średni NBP z tabeli, a kurs zapłaty jest faktyczny, ze średnim NBP 4,2600.
    return DodajRoznice(
        dzien=DATA_OPERACJI,
        numer_dowodu="FX/1/2027",
        rodzaj=rodzaj,
        waluta="EUR",
        kwota_wal=Decimal("1000"),
        kurs_poczatkowy=Decimal("4.3000"),
        data_kursu_poczatkowego=date(2027, 4, 30),
        zrodlo_kursu_poczatkowego=ZrodloKursu.SREDNI_NBP,
        tabela_poczatkowa="000/A/FIKCYJNA/2027",
        kurs_zaplaty=Decimal(kurs_zaplaty),
        data_kursu_zaplaty=DATA_OPERACJI,
        zrodlo_kursu_zaplaty=ZrodloKursu.FAKTYCZNY,
        tabela_zaplaty=None,
        sredni_nbp_zaplaty=Decimal("4.2600"),
        punkt=punkt,
        powiazany=powiazany,
        punkt_reszty=None,
    )


def _zbycie(
    *,
    rodzaj: RodzajSkladnika = RodzajSkladnika.RUCHOMY,
    kwota: str = "40000",
    nabyto: date | None = None,
) -> DodajZbycie:
    return DodajZbycie(
        dzien=DATA_OPERACJI,
        numer_dowodu="SPRZ/1/2027",
        rodzaj=rodzaj,
        grupa=GrupaSkladnika.SRODEK_TRWALY,
        kwota=Decimal(kwota),
        vat_nalezny=None,
        wartosc_poczatkowa=None,
        wycofano=None,
        nabyto=nabyto,
        bez_kontrahenta=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
        nr_ksef=None,
    )


def _popraw(wpis_id: int, kwota: Decimal | None) -> PoprawPrzychod:
    return PoprawPrzychod(
        wpis_id=wpis_id,
        powod="Omyłka",
        kwota=kwota,
        vat_nalezny=None,
        punkt=None,
        powiazany=None,
        zrodlo=None,
        kontrahent_kraj=None,
        kontrahent_numer=None,
    )


def _wiersze(conn: sqlite3.Connection, rodzaj: str) -> list[tuple[int, str, str]]:
    # Kwota w groszach, punkt i rodzaj zapisu wierszy danego rodzaju wpisu, w kolejności zapisu.
    wiersze: list[tuple[int, str, str]] = conn.execute(
        "SELECT kwota_gr, punkt, rodzaj_zapisu FROM ryczalt_przychod WHERE rodzaj_wpisu = ? ORDER BY id",
        (rodzaj,),
    ).fetchall()
    return wiersze


def _suma_wierszy(conn: sqlite3.Connection) -> int:
    wynik: tuple[int] = conn.execute("SELECT COALESCE(SUM(kwota_gr), 0) FROM ryczalt_przychod").fetchone()
    return wynik[0]


def test_f9_przychod_przy_spadku_kursu_daje_ujemna_roznice(conn: sqlite3.Connection) -> None:
    # 4 250 − 4 300 = −50 zł, czyli −5 000 gr.
    wynik = dodaj_roznice(_kontekst(conn), _roznica())
    assert wynik.kwota_razem == Decimal("-50")
    assert _wiersze(conn, "roznica_kursowa") == [(-5000, "5", "pierwotny")]


def test_f10_zaplata_po_kursie_poczatkowym_daje_odmowe_zera(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        dodaj_roznice(_kontekst(conn), _roznica(kurs_zaplaty="4.3000"))
    assert blad.value.kod == "ryczalt.roznica_zerowa"
    assert _wiersze(conn, "roznica_kursowa") == []


def test_f11_zbycie_auta_idzie_do_punktu_7(conn: sqlite3.Connection) -> None:
    # Zbycie auta za 40 000 zł: 4 000 000 gr, punkt 7.
    dodaj_zbycie(_kontekst(conn), _zbycie(kwota="40000"))
    assert _wiersze(conn, "zbycie") == [(4000000, "7", "pierwotny")]


def test_f12_zbycie_znaku_idzie_jako_zbycie_praw(conn: sqlite3.Connection) -> None:
    # Zbycie prawa za 20 000 zł: 2 000 000 gr, punkt zbycia praw.
    dodaj_zbycie(_kontekst(conn), _zbycie(rodzaj=RodzajSkladnika.PRAWO_LUB_NIERUCHOMOSC, kwota="20000"))
    assert _wiersze(conn, "zbycie") == [(2000000, "zbycie_praw", "pierwotny")]


def test_f13_lokal_sprzedany_poza_ryczaltem_nie_daje_wiersza(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        dodaj_zbycie(
            _kontekst(conn),
            _zbycie(rodzaj=RodzajSkladnika.MIESZKALNY, kwota="300000", nabyto=date(2010, 3, 1)),
        )
    assert blad.value.kod == "ryczalt.zbycie_poza_ryczaltem"
    assert _wiersze(conn, "zbycie") == []


def test_f14_poprawka_zbycia_tylko_storno_a_samo_storno_zeruje_sume(conn: sqlite3.Connection) -> None:
    k = _kontekst(conn)
    (wpis_id,) = dodaj_zbycie(k, _zbycie(kwota="40000")).wpisy
    with pytest.raises(Odmowa) as blad:
        popraw_przychod(k, _popraw(wpis_id, Decimal("1000")))
    assert blad.value.kod == "ryczalt.tylko_storno"
    popraw_przychod(k, _popraw(wpis_id, None))
    assert _suma_wierszy(conn) == 0


def test_f28_koszt_przy_wzroscie_kursu_daje_dodatnia_roznice(conn: sqlite3.Connection) -> None:
    # 4 300 − 4 250 = 50 zł, czyli 5 000 gr.
    wynik = dodaj_roznice(_kontekst(conn), _roznica(rodzaj=RodzajRoznicy.KOSZT))
    assert wynik.kwota_razem == Decimal("50")
    assert _wiersze(conn, "roznica_kursowa") == [(5000, "5", "pierwotny")]


def test_f29_p4_w_2027_bez_odpowiedzi_o_powiazaniu_jest_odmowa(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        dodaj_roznice(_kontekst(conn), _roznica(punkt=Punkt.P4, powiazany=None))
    assert blad.value.kod == "ryczalt.brak_powiazania"
    assert blad.value.pole == "powiazany"


def test_f29_punkt_8_jest_poza_ewidencja(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        dodaj_roznice(_kontekst(conn), _roznica(punkt=Punkt.P8))
    assert blad.value.kod == "ryczalt.punkt8_poza_ewidencja"


def test_f29_zbycie_praw_w_roznicy_idzie_osobno(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        dodaj_roznice(_kontekst(conn), _roznica(punkt=Punkt.ZBYCIE_PRAW))
    assert blad.value.kod == "ryczalt.zbycie_osobno"
