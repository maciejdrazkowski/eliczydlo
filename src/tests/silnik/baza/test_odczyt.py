"""Odczyt czynny i do wydruku na małych tabelach z własnym DDL. Dane są fikcyjne."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli, Pozycje
from eliczydlo.silnik.baza.odczyt import sql_czynne, sql_do_wydruku
from eliczydlo.silnik.baza.wzorce import wyzwalacze
from eliczydlo.silnik.baza.zapis import dodaj_zapis, stornuj

TERAZ = datetime(2027, 1, 31, 10, 0, tzinfo=UTC)
CZAS = "2027-01-31T10:00:00.000Z"

DDL = """
CREATE TABLE zamkniecie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ksiega TEXT NOT NULL,
  od TEXT NOT NULL,
  "do" TEXT NOT NULL,
  cofa_id INTEGER REFERENCES zamkniecie (id),
  utworzono TEXT NOT NULL
) STRICT;
CREATE TABLE lista_plac (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  kwota_gr INTEGER NOT NULL,
  koryguje_id INTEGER REFERENCES lista_plac (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_lista_plac_korekta ON lista_plac (koryguje_id)
  WHERE zatwierdzono IS NOT NULL;
CREATE TABLE kpir_wpis (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  lp INTEGER,
  data_ujecia TEXT NOT NULL CHECK (date(data_ujecia) IS data_ujecia),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES kpir_wpis (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  UNIQUE (rok, lp),
  CHECK (zatwierdzono IS NULL OR lp IS NOT NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_kpir_wpis_storno ON kpir_wpis (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE TABLE kpir_wpis_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  wpis_id INTEGER NOT NULL REFERENCES kpir_wpis (id),
  kolumna TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (wpis_id, kolumna)
) STRICT;
"""

OPISY: dict[str, OpisTabeli] = {
    "lista_plac": OpisTabeli(klasa=Klasa.DOKUMENT, tworzy="place", korekta="calosc"),
    "kpir_wpis": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="kpir",
        pozycje=(Pozycje(tabela="kpir_wpis_kwota", klucz="wpis_id", grupa_storna=("kolumna",)),),
        ksiegi=("kpir",),
        data_okresu="data_ujecia",
    ),
}


@pytest.fixture(autouse=True)
def _tabele_testowe(monkeypatch: pytest.MonkeyPatch) -> None:
    for nazwa, opis in OPISY.items():
        monkeypatch.setitem(TABELE, nazwa, opis)


def _baza() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(DDL)
    for tabela, opis in OPISY.items():
        kolumny = tuple(str(wiersz[1]) for wiersz in conn.execute(f"PRAGMA table_info({tabela})"))
        sql = wyzwalacze(tabela, opis, kolumny)
        if sql:
            conn.executescript(sql)
    conn.execute("BEGIN")
    return conn


def _wpis_kpir(conn: sqlite3.Connection, lp: int, data: str, kwota_gr: int) -> int:
    return dodaj_zapis(
        conn,
        "kpir_wpis",
        {
            "rok": 2027,
            "lp": lp,
            "data_ujecia": data,
            "opis": "Sprzedaż",
            "rodzaj_zapisu": "pierwotny",
        },
        {"kpir_wpis_kwota": [{"kolumna": "przychod", "kwota_gr": kwota_gr}]},
        teraz=TERAZ,
    )


def _identyfikatory(conn: sqlite3.Connection, zrodlo: str) -> list[int]:
    return [int(wiersz[0]) for wiersz in conn.execute(f"SELECT id FROM {zrodlo} AS w ORDER BY id")]


def test_lista_500000_z_korekta_520000_daje_520000_w_sql_czynne() -> None:
    conn = _baza()
    lista = dodaj_zapis(conn, "lista_plac", {"rok": 2027, "kwota_gr": 500000}, teraz=TERAZ)
    dodaj_zapis(
        conn,
        "lista_plac",
        {
            "rok": 2027,
            "kwota_gr": 520000,
            "koryguje_id": lista,
            "powod_korekty": "Dodatek",
        },
        teraz=TERAZ,
    )
    suma = conn.execute(f"SELECT SUM(k.kwota_gr) FROM {sql_czynne('lista_plac')} AS k").fetchone()
    assert suma == (520000,)


def test_para_zniesiona_w_tym_samym_miesiacu_nie_wychodzi_z_wydruku() -> None:
    conn = _baza()
    wpis = _wpis_kpir(conn, lp=1, data="2027-01-10", kwota_gr=100000)
    trzeci = _wpis_kpir(conn, lp=2, data="2027-01-15", kwota_gr=5000)
    stornuj(
        conn,
        "kpir_wpis",
        wpis,
        naglowek={"lp": 3, "data_ujecia": "2027-01-20"},
        powod="Zła kwota",
        teraz=TERAZ,
    )
    assert _identyfikatory(conn, sql_do_wydruku("kpir_wpis")) == [trzeci]


def test_para_zniesiona_w_roznych_miesiacach_wychodzi_z_wydruku() -> None:
    conn = _baza()
    wpis = _wpis_kpir(conn, lp=1, data="2027-01-10", kwota_gr=100000)
    storno = stornuj(
        conn,
        "kpir_wpis",
        wpis,
        naglowek={"lp": 2, "data_ujecia": "2027-02-05"},
        powod="Zła kwota",
        teraz=TERAZ,
    )
    assert _identyfikatory(conn, sql_do_wydruku("kpir_wpis")) == [wpis, storno]
