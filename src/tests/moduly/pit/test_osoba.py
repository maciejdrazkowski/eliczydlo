"""Osoba podatnika przy danych rocznych: JDG, spółka cywilna ze wspólnikiem i spółka z o.o. bez osoby."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from eliczydlo.moduly.pit.osoba import osoba_podatnika
from eliczydlo.moduly.rdzen.dane_osoby import Adres, Rola, UdzialWspolnika, UstawWspolnikow, ZapiszOsobe
from eliczydlo.moduly.rdzen.usluga_osoby import ustaw_wspolnikow, zapisz_osobe
from eliczydlo.silnik.firma import Cechy, Firma, Forma, Ksiega, Opodatkowanie, OkresCech, StatusVat
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
SPOLKA_CYWILNA = Cechy(
    forma=Forma.SPOLKA_CYWILNA, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.U_WSPOLNIKOW, vat=StatusVat.CZYNNY
)
SPOLKA_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.CZYNNY,
)
BRAK_ADRESU = Adres(None, None, None, None, None, None, None, None)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "pit-osoba.sqlite")
    yield polaczenie
    polaczenie.close()


def _z_cechami(conn: sqlite3.Connection, cechy: Cechy) -> Kontekst:
    firma = Firma(
        id="firma-testowa",
        nazwa="Firma testowa",
        okresy=(OkresCech(okno=Okno(od=date(2000, 1, 1), do=None), cechy=cechy),),
    )
    return replace(kontekst_testowy(conn), firma=firma)


def _z_okresami(conn: sqlite3.Connection, okresy: tuple[OkresCech, ...]) -> Kontekst:
    firma = Firma(id="firma-testowa", nazwa="Firma testowa", okresy=okresy)
    return replace(kontekst_testowy(conn), firma=firma)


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


def test_jdg_nie_ma_osoby_bo_dane_sa_wlasciciela(conn: sqlite3.Connection) -> None:
    assert osoba_podatnika(_z_cechami(conn, JDG), 2026, None) is None


def test_spolka_zoo_odmawia_bo_placi_cit(conn: sqlite3.Connection) -> None:
    k = _z_cechami(conn, SPOLKA_ZOO)
    with pytest.raises(Odmowa) as blad:
        osoba_podatnika(k, 2026, None)
    assert blad.value.kod == "pit.podatnik_nie_osoba"
    assert blad.value.pole is None


def test_spolka_zoo_odmawia_takze_przy_wskazanym_wspolniku(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        osoba_podatnika(_z_cechami(conn, SPOLKA_ZOO), 2026, "1")
    assert blad.value.kod == "pit.podatnik_nie_osoba"


def test_jdg_do_konca_roku_a_spolka_zoo_od_nowego_roku_daje_osobe_w_roku_jdg(conn: sqlite3.Connection) -> None:
    # Wpis spółki z o.o. 4.01.2027 nie zmienia danych za 2026: w tym roku firma była JDG, więc osoba jest właścicielem.
    okresy = (
        OkresCech(okno=Okno(od=date(2020, 1, 1), do=date(2026, 12, 31)), cechy=JDG),
        OkresCech(okno=Okno(od=date(2027, 1, 4), do=None), cechy=SPOLKA_ZOO),
    )
    k = _z_okresami(conn, okresy)
    assert osoba_podatnika(k, 2026, None) is None
    with pytest.raises(Odmowa) as blad:
        osoba_podatnika(k, 2027, None)
    assert blad.value.kod == "pit.podatnik_nie_osoba"


def test_spolka_cywilna_bez_wspolnika_odmawia_z_polem_wspolnik_id(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa) as blad:
        osoba_podatnika(_z_cechami(conn, SPOLKA_CYWILNA), 2026, None)
    assert blad.value.kod == "pit.licz_dla_wspolnika"
    assert blad.value.pole == "wspolnik_id"


def test_spolka_cywilna_zwraca_osobe_wspolnika(conn: sqlite3.Connection) -> None:
    k = _z_cechami(conn, SPOLKA_CYWILNA)
    anna = _osoba(k, "Anna", "85030700009")
    beata = _osoba(k, "Beata", "44051401458")
    ustaw_wspolnikow(
        k,
        UstawWspolnikow(
            od=date(2026, 1, 1),
            wspolnicy=(
                UdzialWspolnika(osoba_id=anna, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
                UdzialWspolnika(osoba_id=beata, licznik=1, mianownik=2, forma=Opodatkowanie.SKALA),
            ),
        ),
    )
    wiersze = conn.execute("SELECT id, osoba_id FROM wspolnik ORDER BY id").fetchall()
    assert [int(osoba) for _, osoba in wiersze] == [anna, beata]
    assert osoba_podatnika(k, 2026, str(wiersze[0][0])) == anna
    assert osoba_podatnika(k, 2026, str(wiersze[1][0])) == beata


def test_spolka_cywilna_nieznany_wspolnik_odmawia(conn: sqlite3.Connection) -> None:
    with pytest.raises(Odmowa):
        osoba_podatnika(_z_cechami(conn, SPOLKA_CYWILNA), 2026, "999")
