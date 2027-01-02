"""Tabele przyspieszonych odpisów i wpłat na środki trwałe (N03-3-1): schemat i odczyt kosztu wpłat.

Wartości U-01 do U-03 są z przykładów kroku. Dane fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from eliczydlo.moduly.kpir import baza_srodki, usluga_srodki_wplaty_odczyt
from eliczydlo.moduly.kpir.dane_srodki import (
    MetodaAmortyzacji,
    OpisSkladnika,
    RodzajStawki,
    RodzajWEwidencji,
    RytmOdpisow,
    SposobNabycia,
    SrodekTrwaly,
)
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.baza.kontrola_schematu import sprawdz
from eliczydlo.silnik.kontekst import Kontekst
from tests.atrapy.kontekst import baza_testowa, kontekst_testowy

TERAZ = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
CHWILA = chwila_utc(TERAZ)

NOWE_TABELE = (
    "srodek_trwaly_metoda",
    "srodek_wplata",
    "srodek_wplata_powiazanie",
    "srodek_wplata_cofniecie",
    "samochod_srodka",
    "samochod_wydatek",
    "pojazd_ewidencja",
    "pojazd_licznik",
    "pojazd_przejazd",
    "pojazd_potwierdzenie",
    "srodek_trwaly_wykreslenie",
)


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    polaczenie = baza_testowa(tmp_path / "wplaty.sqlite")
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def k(conn: sqlite3.Connection) -> Kontekst:
    return kontekst_testowy(conn)


def _srodek() -> SrodekTrwaly:
    """Drukarka 3D kupiona fakturą, liniowo, 3000 zł. Dane fikcyjne."""
    return SrodekTrwaly(
        id=0,
        nazwa="Drukarka 3D",
        numer_inwentarzowy=None,
        rodzaj=RodzajWEwidencji.SRODEK_TRWALY,
        rodzaj_wnip=None,
        sposob_powstania_firmy=None,
        symbol_kst=None,
        kod_wykazu=None,
        samochod_osobowy=None,
        kategoria_samochodu=None,
        oddawany_w_najem=None,
        wlasny_lub_uprawniony=True,
        kompletny=True,
        zrodlo_kapitalowe=None,
        sposob_nabycia=SposobNabycia.KUPNO,
        data_nabycia=date(2026, 11, 20),
        data_przyjecia=date(2026, 12, 1),
        data_wprowadzenia=date(2026, 12, 1),
        dokument="FV 12/2026",
        rodzaj_dokumentu="faktura",
        wartosc_poczatkowa=Decimal("3000.00"),
        metoda=MetodaAmortyzacji.LINIOWA,
        rodzaj_stawki=RodzajStawki.WYKAZ,
        stawka=Decimal("0.20"),
        wspolczynnik=Decimal("1"),
        rytm=RytmOdpisow.MIESIECZNY,
        sezon_od=None,
        sezon_do=None,
        podzial_sezonu=None,
        uzywany_ulepszony=None,
        odpisy_przed=Decimal("0"),
        odpisy_przed_do=None,
        odpisy_przed_bilansowe=None,
        czesc_sfinansowana=Decimal("0"),
        faktura_zakupu_id=None,
        z_dawnej_ewidencji=False,
        opis_skladnika=OpisSkladnika(
            opis=None,
            lokalizacja=None,
            miejsce_uzytkowania=None,
            osoba_odpowiedzialna=None,
            stan_techniczny=None,
            numer_rejestracyjny=None,
            numer_vin=None,
            emisja_co2=None,
            naped=None,
        ),
    )


def _srodek_id(conn: sqlite3.Connection) -> int:
    return baza_srodki.wstaw_srodek(conn, _srodek(), TERAZ)


def _wplata(conn: sqlite3.Connection, srodek_id: int, kwota_gr: int, koszt_gr: int) -> int:
    kursor = conn.execute(
        "INSERT INTO srodek_wplata (data, opis, kwota_gr, koszt_gr, rodzaj_zapisu, utworzono) "
        "VALUES ('2026-06-15', 'Wpłata na drukarkę', ?, ?, 'pierwotny', ?)",
        (kwota_gr, koszt_gr, CHWILA),
    )
    wplata_id = kursor.lastrowid
    assert wplata_id is not None
    conn.execute(
        "INSERT INTO srodek_wplata_powiazanie (srodek_wplata_id, srodek_trwaly_id, utworzono) VALUES (?, ?, ?)",
        (wplata_id, srodek_id, CHWILA),
    )
    return wplata_id


def test_migracja_zaklada_wszystkie_tabele_kroku_i_schemat_sie_zgadza(conn: sqlite3.Connection) -> None:
    nazwy = {w[0] for w in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for tabela in NOWE_TABELE:
        assert tabela in nazwy, tabela
    assert sprawdz(conn) == ()


def test_u01_bez_wplaty_koszt_wynosi_zero(conn: sqlite3.Connection, k: Kontekst) -> None:
    srodek_id = _srodek_id(conn)
    assert usluga_srodki_wplaty_odczyt.wplata_w_kosztach(k, srodek_id) == Decimal("0")


def test_u02_wplata_30000_powiazana_daje_koszt_30000(conn: sqlite3.Connection, k: Kontekst) -> None:
    srodek_id = _srodek_id(conn)
    _wplata(conn, srodek_id, kwota_gr=3_000_000, koszt_gr=3_000_000)
    assert usluga_srodki_wplaty_odczyt.wplata_w_kosztach(k, srodek_id) == Decimal("30000")


def test_u03_wplata_cofnieta_nie_liczy_sie_do_kosztow(conn: sqlite3.Connection, k: Kontekst) -> None:
    srodek_id = _srodek_id(conn)
    wplata_id = _wplata(conn, srodek_id, kwota_gr=3_000_000, koszt_gr=3_000_000)
    conn.execute(
        "INSERT INTO srodek_wplata_cofniecie (srodek_wplata_id, zdarzenie, dzien, kwota_gr, utworzono) "
        "VALUES (?, 'zwrot', '2026-07-01', ?, ?)",
        (wplata_id, 3_000_000, CHWILA),
    )
    assert usluga_srodki_wplaty_odczyt.wplata_w_kosztach(k, srodek_id) == Decimal("0")
