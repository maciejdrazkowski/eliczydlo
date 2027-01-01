"""Zapis, storno, cofnięcie i dopięcie na małych tabelach z własnym DDL.

Tabele tworzy generator `wyzwalacze`, bez migracji rdzenia. Dane są fikcyjne.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from eliczydlo.silnik.baza.bledy import jako_odmowa
from eliczydlo.silnik.baza.klasy import TABELE, Klasa, OpisTabeli, Pozycje
from eliczydlo.silnik.baza.wzorce import wyzwalacze
from eliczydlo.silnik.baza.zapis import cofnij, dodaj_zapis, dopnij, stornuj
from eliczydlo.silnik.odmowa import Odmowa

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
CREATE TABLE ryczalt_przychod (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_uzyskania TEXT NOT NULL CHECK (date(data_uzyskania) IS data_uzyskania),
  opis TEXT NOT NULL CHECK (trim(opis) <> ''),
  kwota_gr INTEGER NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES ryczalt_przychod (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_ryczalt_przychod_storno ON ryczalt_przychod (koryguje_id)
  WHERE rodzaj_zapisu = 'storno';
CREATE TABLE zaplata (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_zaplaty TEXT NOT NULL CHECK (date(data_zaplaty) IS data_zaplaty),
  kwota_gr INTEGER,
  kwota_wal TEXT,
  waluta TEXT,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES zaplata (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((kwota_wal IS NULL) = (waluta IS NULL)),
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE UNIQUE INDEX uq_zaplata_storno ON zaplata (koryguje_id) WHERE rodzaj_zapisu = 'storno';
CREATE TABLE rata (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data_platnosci TEXT NOT NULL CHECK (date(data_platnosci) IS data_platnosci),
  kwota_gr INTEGER NOT NULL,
  w_tym_odsetki_gr INTEGER,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES rata (id),
  powod_korekty TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE TABLE zwolnienie (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rodzaj TEXT NOT NULL,
  od TEXT CHECK (date(od) IS od),
  cofa_id INTEGER UNIQUE REFERENCES zwolnienie (id),
  powod_cofniecia TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((cofa_id IS NULL) = (powod_cofniecia IS NULL))
) STRICT;
"""

OPISY: dict[str, OpisTabeli] = {
    "kpir_wpis": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="kpir",
        pozycje=(Pozycje(tabela="kpir_wpis_kwota", klucz="wpis_id", grupa_storna=("kolumna",)),),
        ksiegi=("kpir",),
        data_okresu="data_ujecia",
    ),
    "ryczalt_przychod": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="ryczalt",
        ksiegi=("ryczalt",),
        data_okresu="data_uzyskania",
    ),
    "zaplata": OpisTabeli(klasa=Klasa.ZAPIS, tworzy="faktury"),
    "rata": OpisTabeli(klasa=Klasa.ZAPIS, tworzy="place", dopinane=("w_tym_odsetki_gr",)),
    "zwolnienie": OpisTabeli(klasa=Klasa.DECYZJA, tworzy="vat", klucz_czynny=("rodzaj", "od")),
}

# Dekret z bilansem: generator z kontraktu jeszcze nie ma wzorca dla `bilans`.
DDL_DEKRET = """
CREATE TABLE dekret (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  opis TEXT NOT NULL,
  rodzaj_zapisu TEXT NOT NULL CHECK (rodzaj_zapisu IN ('pierwotny','storno','poprawka')),
  koryguje_id INTEGER REFERENCES dekret (id),
  powod_korekty TEXT,
  zatwierdzono TEXT,
  utworzono TEXT NOT NULL,
  CHECK ((rodzaj_zapisu = 'pierwotny') = (koryguje_id IS NULL)),
  CHECK ((koryguje_id IS NULL) = (powod_korekty IS NULL))
) STRICT;
CREATE TABLE dekret_kwota (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dekret_id INTEGER NOT NULL REFERENCES dekret (id),
  kolumna TEXT NOT NULL CHECK (kolumna IN ('WN','MA')),
  kwota_gr INTEGER NOT NULL,
  utworzono TEXT NOT NULL
) STRICT;
"""

OPISY_DEKRET: dict[str, OpisTabeli] = {
    "dekret": OpisTabeli(
        klasa=Klasa.ZAPIS,
        tworzy="ksiegi",
        pozycje=(Pozycje(tabela="dekret_kwota", klucz="dekret_id", grupa_storna=("kolumna",)),),
        bilans=True,
    ),
}


@pytest.fixture(autouse=True)
def _tabele_testowe(monkeypatch: pytest.MonkeyPatch) -> None:
    for nazwa, opis in {**OPISY, **OPISY_DEKRET}.items():
        monkeypatch.setitem(TABELE, nazwa, opis)


def _baza(ddl: str, opisy: Mapping[str, OpisTabeli]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(ddl)
    for tabela, opis in opisy.items():
        kolumny = tuple(str(wiersz[1]) for wiersz in conn.execute(f"PRAGMA table_info({tabela})"))
        sql = wyzwalacze(tabela, opis, kolumny)
        if sql:
            conn.executescript(sql)
    conn.execute("BEGIN")
    return conn


def _suma(conn: sqlite3.Connection, zapytanie: str) -> int:
    wiersz = conn.execute(zapytanie).fetchone()
    assert wiersz is not None
    return int(wiersz[0])


def _kod(blad: sqlite3.IntegrityError) -> str:
    odmowa = jako_odmowa(blad)
    assert isinstance(odmowa, Odmowa)
    return odmowa.kod


def _wpis_kpir(conn: sqlite3.Connection, lp: int, kwota_gr: int) -> int:
    return dodaj_zapis(
        conn,
        "kpir_wpis",
        {
            "rok": 2027,
            "lp": lp,
            "data_ujecia": "2027-01-10",
            "opis": "Sprzedaż",
            "rodzaj_zapisu": "pierwotny",
        },
        {"kpir_wpis_kwota": [{"kolumna": "przychod", "kwota_gr": kwota_gr}]},
        teraz=TERAZ,
    )


def _przychod(conn: sqlite3.Connection, data: str = "2027-01-15") -> int:
    return dodaj_zapis(
        conn,
        "ryczalt_przychod",
        {"data_uzyskania": data, "opis": "Usługa", "kwota_gr": 50000, "rodzaj_zapisu": "pierwotny"},
        teraz=TERAZ,
    )


def test_poprawka_kpir_daje_90000_gr() -> None:
    conn = _baza(DDL, OPISY)
    wpis = _wpis_kpir(conn, lp=1, kwota_gr=100000)
    stornuj(conn, "kpir_wpis", wpis, naglowek={"lp": 2}, powod="Zła kwota", teraz=TERAZ)
    dodaj_zapis(
        conn,
        "kpir_wpis",
        {
            "rok": 2027,
            "lp": 3,
            "data_ujecia": "2027-01-10",
            "opis": "Sprzedaż",
            "rodzaj_zapisu": "poprawka",
            "koryguje_id": wpis,
            "powod_korekty": "Zła kwota",
        },
        {"kpir_wpis_kwota": [{"kolumna": "przychod", "kwota_gr": 90000}]},
        teraz=TERAZ,
    )
    assert _suma(conn, "SELECT kwota_gr FROM kpir_wpis_kwota WHERE wpis_id = 2") == -100000
    assert _suma(conn, "SELECT SUM(kwota_gr) FROM kpir_wpis_kwota") == 90000


def test_storno_kpir_z_kwota_minus_99999_odrzucone() -> None:
    conn = _baza(DDL, OPISY)
    wpis = _wpis_kpir(conn, lp=1, kwota_gr=100000)
    with pytest.raises(sqlite3.IntegrityError) as blad:
        dodaj_zapis(
            conn,
            "kpir_wpis",
            {
                "rok": 2027,
                "lp": 2,
                "data_ujecia": "2027-01-10",
                "opis": "Storno",
                "rodzaj_zapisu": "storno",
                "koryguje_id": wpis,
                "powod_korekty": "Zła kwota",
            },
            {"kpir_wpis_kwota": [{"kolumna": "przychod", "kwota_gr": -99999}]},
            teraz=TERAZ,
        )
    assert _kod(blad.value) == "baza.storno_niezgodne"


def test_storno_przychodu_ryczaltu_daje_zero() -> None:
    conn = _baza(DDL, OPISY)
    przychod = _przychod(conn)
    stornuj(
        conn,
        "ryczalt_przychod",
        przychod,
        naglowek={"data_uzyskania": "2027-01-20"},
        powod="Zwrot",
        teraz=TERAZ,
    )
    assert _suma(conn, "SELECT kwota_gr FROM ryczalt_przychod WHERE id = 2") == -50000
    assert _suma(conn, "SELECT SUM(kwota_gr) FROM ryczalt_przychod") == 0


def test_przychod_ryczaltu_w_zamknietym_miesiacu_odrzucony() -> None:
    conn = _baza(DDL, OPISY)
    conn.execute(
        "INSERT INTO zamkniecie (ksiega, od, \"do\", cofa_id, utworzono) "
        "VALUES ('ryczalt', '2027-01-01', '2027-01-31', NULL, ?)",
        (CZAS,),
    )
    with pytest.raises(sqlite3.IntegrityError) as blad:
        _przychod(conn, data="2027-01-15")
    assert _kod(blad.value) == "baza.okres_zamkniety"


def test_storno_zaplaty_daje_zero() -> None:
    conn = _baza(DDL, OPISY)
    zaplata = dodaj_zapis(
        conn,
        "zaplata",
        {"data_zaplaty": "2027-01-15", "kwota_gr": 100000, "rodzaj_zapisu": "pierwotny"},
        teraz=TERAZ,
    )
    stornuj(
        conn,
        "zaplata",
        zaplata,
        naglowek={"data_zaplaty": "2027-01-20"},
        powod="Zwrot",
        teraz=TERAZ,
    )
    assert _suma(conn, "SELECT SUM(kwota_gr) FROM zaplata") == 0


def test_storno_zaplaty_w_walucie_ma_minus_100_00() -> None:
    conn = _baza(DDL, OPISY)
    zaplata = dodaj_zapis(
        conn,
        "zaplata",
        {
            "data_zaplaty": "2027-01-15",
            "kwota_gr": 40000,
            "kwota_wal": "100.00",
            "waluta": "EUR",
            "rodzaj_zapisu": "pierwotny",
        },
        teraz=TERAZ,
    )
    stornuj(
        conn,
        "zaplata",
        zaplata,
        naglowek={"data_zaplaty": "2027-01-20"},
        powod="Zwrot",
        teraz=TERAZ,
    )
    wiersz = conn.execute("SELECT kwota_wal FROM zaplata WHERE id = 2").fetchone()
    assert wiersz == ("-100.00",)


def test_dekret_wn_123000_ma_100000_i_23000_przechodzi() -> None:
    conn = _baza(DDL_DEKRET, OPISY_DEKRET)
    dodaj_zapis(
        conn,
        "dekret",
        {"opis": "Zakup", "rodzaj_zapisu": "pierwotny"},
        {
            "dekret_kwota": [
                {"kolumna": "WN", "kwota_gr": 123000},
                {"kolumna": "MA", "kwota_gr": 100000},
                {"kolumna": "MA", "kwota_gr": 23000},
            ]
        },
        teraz=TERAZ,
    )
    assert _suma(conn, "SELECT COUNT(*) FROM dekret WHERE zatwierdzono IS NOT NULL") == 1


def test_dekret_z_ma_22999_daje_bilans() -> None:
    conn = _baza(DDL_DEKRET, OPISY_DEKRET)
    with pytest.raises(sqlite3.IntegrityError) as blad:
        dodaj_zapis(
            conn,
            "dekret",
            {"opis": "Zakup", "rodzaj_zapisu": "pierwotny"},
            {
                "dekret_kwota": [
                    {"kolumna": "WN", "kwota_gr": 123000},
                    {"kolumna": "MA", "kwota_gr": 100000},
                    {"kolumna": "MA", "kwota_gr": 22999},
                ]
            },
            teraz=TERAZ,
        )
    assert _kod(blad.value) == "baza.bilans"


def test_storno_wpisu_roboczego_odrzucone() -> None:
    conn = _baza(DDL, OPISY)
    conn.execute(
        "INSERT INTO kpir_wpis (rok, lp, data_ujecia, opis, rodzaj_zapisu, utworzono) "
        "VALUES (2027, NULL, '2027-01-10', 'Roboczy', 'pierwotny', ?)",
        (CZAS,),
    )
    conn.execute(
        "INSERT INTO kpir_wpis_kwota (wpis_id, kolumna, kwota_gr, utworzono) "
        "VALUES (1, 'przychod', 100000, ?)",
        (CZAS,),
    )
    with pytest.raises(sqlite3.IntegrityError) as blad:
        stornuj(conn, "kpir_wpis", 1, naglowek={"lp": 2}, powod="Pomyłka", teraz=TERAZ)
    assert _kod(blad.value) == "baza.storno_niezgodne"


def test_drugie_storno_odrzucone_przez_unikat() -> None:
    conn = _baza(DDL, OPISY)
    wpis = _wpis_kpir(conn, lp=1, kwota_gr=100000)
    stornuj(conn, "kpir_wpis", wpis, naglowek={"lp": 2}, powod="Pomyłka", teraz=TERAZ)
    with pytest.raises(sqlite3.IntegrityError) as blad:
        stornuj(conn, "kpir_wpis", wpis, naglowek={"lp": 3}, powod="Pomyłka", teraz=TERAZ)
    assert jako_odmowa(blad.value) is None


def test_insert_or_replace_zatwierdzonego_wiersza_daje_podmiane() -> None:
    conn = _baza(DDL, OPISY)
    wpis = _wpis_kpir(conn, lp=1, kwota_gr=100000)
    conn.execute("PRAGMA recursive_triggers = OFF")
    with pytest.raises(sqlite3.IntegrityError) as blad:
        # Nowy wiersz jest roboczy, więc jedynym wyzwalaczem zostaje podmiana zatwierdzonego wpisu.
        conn.execute(
            "INSERT OR REPLACE INTO kpir_wpis (id, rok, lp, data_ujecia, opis, rodzaj_zapisu, "
            "utworzono) VALUES (?, 2027, 1, '2027-01-10', 'Zmieniony', 'pierwotny', ?)",
            (wpis, CZAS),
        )
    assert _kod(blad.value) == "baza.podmiana"


def test_cofnij_zapisuje_wiersz_cofniecia() -> None:
    conn = _baza(DDL, OPISY)
    conn.execute(
        "INSERT INTO zwolnienie (rodzaj, od, utworzono) VALUES ('ryczalt', '2027-01-01', ?)",
        (CZAS,),
    )
    cofniecie = cofnij(conn, "zwolnienie", 1, powod="Pomyłka", teraz=TERAZ)
    # Kolumna NOT NULL wymaga, żeby wiersz cofający powtórzył dane cofanego.
    wiersz = conn.execute(
        "SELECT cofa_id, powod_cofniecia, rodzaj, od FROM zwolnienie WHERE id = ?", (cofniecie,)
    ).fetchone()
    assert wiersz == (1, "Pomyłka", "ryczalt", "2027-01-01")
    # Po cofnięciu taki sam wpis jest znów czynny, więc przechodzi.
    conn.execute(
        "INSERT INTO zwolnienie (rodzaj, od, utworzono) VALUES ('ryczalt', '2027-01-01', ?)",
        (CZAS,),
    )


def test_dopnij_kolumne_tylko_raz() -> None:
    conn = _baza(DDL, OPISY)
    rata = dodaj_zapis(
        conn,
        "rata",
        {"data_platnosci": "2027-01-15", "kwota_gr": 50000, "rodzaj_zapisu": "pierwotny"},
        teraz=TERAZ,
    )
    dopnij(conn, "rata", rata, {"w_tym_odsetki_gr": 500})
    with pytest.raises(sqlite3.IntegrityError) as blad:
        dopnij(conn, "rata", rata, {"w_tym_odsetki_gr": 600})
    assert _kod(blad.value) == "baza.zapis_niezmienny"
    with pytest.raises(ValueError):
        dopnij(conn, "rata", rata, {"kwota_gr": 1})


def test_zapis_wymaga_otwartej_transakcji() -> None:
    conn = _baza(DDL, OPISY)
    conn.execute("COMMIT")
    with pytest.raises(RuntimeError):
        _przychod(conn)


def test_obcy_blad_bazy_nie_jest_odmowa() -> None:
    assert jako_odmowa(sqlite3.IntegrityError("UNIQUE constraint failed: kpir_wpis.rok")) is None
