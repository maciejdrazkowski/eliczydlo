"""Klucz czynny zapisu: czynny jest wiersz, którego nie odwrócił storno, a klucz z kolumną dodaną po migracji."""

from __future__ import annotations

import sqlite3

import pytest

from eliczydlo.silnik.baza.klasy import Klasa, Klucz, OpisTabeli
from eliczydlo.silnik.baza.wzorce import wyzwalacze

JEST_CZYNNY = "baza.jest_czynny"
STORNO_NIEZGODNE = "baza.storno_niezgodne"
CZAS = "2027-01-31T10:00:00.000Z"
TABELA = "probny_wplata"
WYZWALACZ_CZYNNY = "trg_probny_wplata_czynny"

# Zapis jak `wplata`: bez `cofa_id`, storno wskazuje oryginał przez `koryguje_id`.
# Kolumna `wyciag_pozycja_id` dochodzi później przez `ADD COLUMN`.
DDL = """
CREATE TABLE probny_wplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL,
  okres TEXT NOT NULL,
  osoba_id INTEGER,
  kwota_gr INTEGER NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES probny_wplata (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_probny_wplata_storno ON probny_wplata (koryguje_id)
  WHERE rodzaj_zapisu = 'storno';
"""

OPIS = OpisTabeli(
    klasa=Klasa.ZAPIS,
    tworzy="rdzen",
    klucz_czynny=("wyciag_pozycja_id", "rodzaj", "okres", "osoba_id"),
    klucz_gdy="wyciag_pozycja_id",
    klucze=(Klucz(("koryguje_id",), gdy=(("rodzaj_zapisu", "= 'storno'"),)),),
)


def _kolumny(conn: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(str(wiersz[1]) for wiersz in conn.execute(f"PRAGMA table_info({TABELA})"))


def _baza() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(DDL)
    conn.execute("ALTER TABLE probny_wplata ADD COLUMN wyciag_pozycja_id INTEGER")
    conn.executescript(wyzwalacze(TABELA, OPIS, _kolumny(conn)))
    return conn


def _zapis(
    conn: sqlite3.Connection,
    *,
    wyciag: int | None = 1,
    rodzaj_zapisu: str = "pierwotny",
    koryguje_id: int | None = None,
    kwota: int = 100,
    powod: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO probny_wplata (wyciag_pozycja_id, rodzaj, okres, osoba_id, kwota_gr, rodzaj_zapisu, "
        "koryguje_id, powod_korekty, utworzono) VALUES (?, 'ZUS', '2027-01', NULL, ?, ?, ?, ?, ?)",
        (wyciag, kwota, rodzaj_zapisu, koryguje_id, powod, CZAS),
    )


def test_po_dodaniu_kolumny_klucza_gdy_powstaje_wyzwalacz_czynny() -> None:
    conn = _baza()
    nazwy = conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?", (TABELA,))
    assert WYZWALACZ_CZYNNY in {nazwa for (nazwa,) in nazwy}


def test_drugi_czynny_zapis_z_tym_samym_wyciagiem_odrzucony() -> None:
    conn = _baza()
    _zapis(conn)
    with pytest.raises(sqlite3.IntegrityError, match=JEST_CZYNNY):
        _zapis(conn)


def test_storno_przechodzi_a_po_nim_zapis_na_nowo_przechodzi() -> None:
    conn = _baza()
    _zapis(conn)
    _zapis(conn, rodzaj_zapisu="storno", koryguje_id=1, kwota=-100, powod="Pomyłka w kwocie")
    _zapis(conn)


def test_storno_ktore_nie_znosi_kwoty_odrzucone() -> None:
    conn = _baza()
    _zapis(conn)
    with pytest.raises(sqlite3.IntegrityError, match=STORNO_NIEZGODNE):
        _zapis(conn, rodzaj_zapisu="storno", koryguje_id=1, kwota=-50, powod="Pomyłka w kwocie")


def test_zapis_bez_wyciagu_nie_blokuje_kolejnego_bez_wyciagu() -> None:
    conn = _baza()
    _zapis(conn, wyciag=None)
    _zapis(conn, wyciag=None)
