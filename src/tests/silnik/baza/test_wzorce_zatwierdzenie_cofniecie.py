"""Zabezpieczenia zatwierdzenia i cofnięcia: każde ma przypadek odmowy i przypadek przejścia."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.silnik.baza.klasy import Klasa, Klucz, OpisTabeli, Pozycje
from eliczydlo.silnik.baza.wzorce import wyzwalacze
from tabele_probne import DDL, OPISY

WSTAW_ROBOCZY = "baza.wstaw_roboczy"
ZAPIS_PUSTY = "baza.zapis_pusty"
COFA_NIEZGODNE = "baza.cofa_niezgodne"
CZAS = "2027-01-31T10:00:00.000Z"

# Zapis bez pozycji, którego zatwierdzenie wymaga powodu braku. Tylko tu jest `puste_gdy`,
# więc tabela dostaje własne DDL i nie zmienia wspólnych tabel próbnych.
DDL_POWOD = """
CREATE TABLE probny_zapis_powod (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rok INTEGER NOT NULL,
  lp INTEGER,
  opis TEXT NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno')),
  koryguje_id INTEGER REFERENCES probny_zapis_powod (id),
  powod_korekty TEXT,
  powod_braku TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  UNIQUE (rok, lp),
  CHECK (zatwierdzono IS NULL OR lp IS NOT NULL),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE TABLE probny_zapis_powod_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zapis_id INTEGER NOT NULL REFERENCES probny_zapis_powod (id),
  kolumna TEXT NOT NULL,
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL,
  UNIQUE (zapis_id, kolumna)
) STRICT;
"""

OPISY_POWOD: dict[str, OpisTabeli] = {
    "probny_zapis_powod": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="rdzen",
        pozycje=(
            Pozycje(tabela="probny_zapis_powod_kwota", klucz="zapis_id", grupa_storna=("kolumna",)),
        ),
        klucze=(Klucz(("rok", "lp")),),
        puste_gdy="powod_braku",
    ),
}


def _baza() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(DDL)
    conn.executescript(DDL_POWOD)
    for tabela, opis in {**OPISY, **OPISY_POWOD}.items():
        kolumny = tuple(str(wiersz[1]) for wiersz in conn.execute(f"PRAGMA table_info({tabela})"))
        sql = wyzwalacze(tabela, opis, kolumny)
        if sql:
            conn.executescript(sql)
    return conn


def _decyzja(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO probny_decyzja (pozycja, rodzaj, okres, osoba_id, utworzono) "
        "VALUES ('ryczalt', 'zaliczka', '2027-01', NULL, ?)",
        (CZAS,),
    )


def _cofnij(conn: sqlite3.Connection, cofa_id: int) -> None:
    conn.execute(
        "INSERT INTO probny_decyzja (pozycja, rodzaj, okres, osoba_id, cofa_id, powod_cofniecia, utworzono) "
        "VALUES ('ryczalt', 'zaliczka', '2027-01', NULL, ?, 'Pomyłka w kwocie', ?)",
        (cofa_id, CZAS),
    )


def _zapis_roboczy(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO probny_zapis (rok, data_ujecia, opis, rodzaj_zapisu, utworzono) "
        "VALUES (2027, '2027-01-10', 'Sprzedaż', 'pierwotny', ?)",
        (CZAS,),
    )


def _zatwierdz_zapis(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE probny_zapis SET lp = 1, zatwierdzono = ? WHERE id = 1", (CZAS,))


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO probny_zapis (rok, lp, data_ujecia, opis, rodzaj_zapisu, zatwierdzono, utworzono) "
        "VALUES (2027, 1, '2027-01-10', 'Sprzedaż', 'pierwotny', ?, ?)",
        "INSERT INTO probny_dokument (numer, data_wystawienia, korekta, zatwierdzono, utworzono) "
        "VALUES ('FV/1', '2027-01-10', 'calosc', ?, ?)",
    ],
    ids=["zapis", "dokument"],
)
def test_wstaw_zatwierdzony_od_razu_odrzucony(sql: str) -> None:
    conn = _baza()
    with pytest.raises(sqlite3.IntegrityError, match=WSTAW_ROBOCZY):
        conn.execute(sql, (CZAS, CZAS))


def test_wstaw_roboczy_przechodzi() -> None:
    conn = _baza()
    _zapis_roboczy(conn)
    conn.execute(
        "INSERT INTO probny_dokument (numer, data_wystawienia, korekta, utworzono) "
        "VALUES ('FV/1', '2027-01-10', 'calosc', ?)",
        (CZAS,),
    )


def test_zapis_bez_pozycji_nie_zatwierdza_sie() -> None:
    conn = _baza()
    _zapis_roboczy(conn)
    with pytest.raises(sqlite3.IntegrityError, match=ZAPIS_PUSTY):
        _zatwierdz_zapis(conn)


def test_zapis_z_pozycja_zatwierdza_sie() -> None:
    conn = _baza()
    _zapis_roboczy(conn)
    conn.execute(
        "INSERT INTO probny_zapis_kwota (zapis_id, kolumna, kwota_gr, utworzono) VALUES (1, 'przychod', 500, ?)",
        (CZAS,),
    )
    _zatwierdz_zapis(conn)


def test_zapis_bez_pozycji_z_powodem_braku_zatwierdza_sie() -> None:
    conn = _baza()
    conn.execute(
        "INSERT INTO probny_zapis_powod (rok, opis, rodzaj_zapisu, powod_braku, utworzono) "
        "VALUES (2027, 'Brak obrotu', 'pierwotny', 'Nie było sprzedaży', ?)",
        (CZAS,),
    )
    conn.execute("UPDATE probny_zapis_powod SET lp = 1, zatwierdzono = ? WHERE id = 1", (CZAS,))


def test_zapis_bez_pozycji_i_bez_powodu_braku_nie_zatwierdza_sie() -> None:
    conn = _baza()
    conn.execute(
        "INSERT INTO probny_zapis_powod (rok, opis, rodzaj_zapisu, utworzono) "
        "VALUES (2027, 'Brak obrotu', 'pierwotny', ?)",
        (CZAS,),
    )
    with pytest.raises(sqlite3.IntegrityError, match=ZAPIS_PUSTY):
        conn.execute("UPDATE probny_zapis_powod SET lp = 1, zatwierdzono = ? WHERE id = 1", (CZAS,))


def test_cofniecie_cofniecia_odrzucone() -> None:
    conn = _baza()
    _decyzja(conn)
    _cofnij(conn, 1)
    with pytest.raises(sqlite3.IntegrityError, match=COFA_NIEZGODNE):
        _cofnij(conn, 2)


def test_cofniecie_wpisu_przechodzi() -> None:
    conn = _baza()
    _decyzja(conn)
    _cofnij(conn, 1)
