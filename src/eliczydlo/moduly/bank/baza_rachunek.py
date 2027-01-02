"""Zapytania i zapisy kartoteki rachunków. Funkcje nie sprawdzają reguł, to robi usługa."""

from __future__ import annotations

import sqlite3

from eliczydlo.silnik.baza.odczyt import sql_czynne

# Kolejność kolumn jak w `_Wiersz`. Nazwa `do` jest słowem kluczowym, więc idzie w cudzysłowie.
_KOLUMNY = 'id, czyj, nip, nazwa, numer, numer_norm, bank, waluta, rodzaj, zrodlo, zrodlo_dzien, domyslny, od, "do", wycofano'

type Wiersz = tuple[
    int, str, str | None, str, str, str, str | None, str | None, str | None, str, str | None, int, str | None, str | None, str | None
]


def wiersze(conn: sqlite3.Connection, czyj: str | None) -> list[Wiersz]:
    # Własne rachunki idą przed rachunkami kontrahentów, w grupie po nazwie i numerze wpisu.
    where, parametry = ("", ()) if czyj is None else ("WHERE czyj = ?", (czyj,))
    return conn.execute(
        f"SELECT {_KOLUMNY} FROM rachunek_bankowy {where} "
        "ORDER BY CASE czyj WHEN 'wlasny' THEN 0 ELSE 1 END, nazwa, id",
        parametry,
    ).fetchall()


def wiersz_po_id(conn: sqlite3.Connection, rachunek_id: int) -> Wiersz | None:
    wiersz: Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM rachunek_bankowy WHERE id = ?", (rachunek_id,)
    ).fetchone()
    return wiersz


def wiersz_po_numerze(conn: sqlite3.Connection, numer_norm: str) -> Wiersz | None:
    wiersz: Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM rachunek_bankowy WHERE numer_norm = ?", (numer_norm,)
    ).fetchone()
    return wiersz


def rachunki_firmy(conn: sqlite3.Connection) -> list[Wiersz]:
    return conn.execute(
        f"SELECT {_KOLUMNY} FROM rachunek_bankowy WHERE czyj = 'wlasny' AND waluta IS NOT NULL ORDER BY id"
    ).fetchall()


def numery_z_wyciagu(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT rachunek FROM wyciag_pozycja ORDER BY rachunek")]


def czy_na_wyciagu(conn: sqlite3.Connection, numer_norm: str) -> bool:
    return conn.execute("SELECT 1 FROM wyciag_pozycja WHERE rachunek = ? LIMIT 1", (numer_norm,)).fetchone() is not None


def ostatnie_sprawdzenia_wykazu(conn: sqlite3.Connection) -> dict[str, tuple[bool, str]]:
    # Ostatni wynik wyprzedza starszy, więc zapytania idą w kolejności wpisu.
    wynik: dict[str, tuple[bool, str]] = {}
    for rachunek, wartosc, dzien in conn.execute(
        "SELECT rachunek, wynik, na_dzien FROM kontrahent_sprawdzenie "
        "WHERE rodzaj = 'rachunek' AND wynik IS NOT NULL ORDER BY id"
    ):
        wynik[rachunek] = (bool(wartosc), dzien)
    return wynik


def czynna_zaplata_z_wyciagu(conn: sqlite3.Connection, numer_norm: str) -> bool:
    # Czynne zapłaty czyta się tylko przez `sql_czynne`, bo wycofane wiersze nie liczą się do salda.
    zapytanie = (
        "SELECT 1 FROM wyciag_pozycja AS p JOIN "
        f"{sql_czynne('zaplata')} AS z ON z.wyciag_pozycja_id = p.id "
        "WHERE p.rachunek = ? LIMIT 1"
    )
    return conn.execute(zapytanie, (numer_norm,)).fetchone() is not None


def waluta_innej_pozycji(conn: sqlite3.Connection, numer_norm: str, waluta: str) -> str | None:
    # Pozycja bez waluty z pliku idzie za walutą rachunku, więc tu liczą się tylko podane waluty.
    wiersz = conn.execute(
        "SELECT waluta FROM wyciag_pozycja WHERE rachunek = ? AND waluta IS NOT NULL AND waluta <> ? LIMIT 1",
        (numer_norm, waluta),
    ).fetchone()
    return None if wiersz is None else wiersz[0]


def wstaw(
    conn: sqlite3.Connection,
    *,
    czyj: str,
    nip: str | None,
    nazwa: str,
    numer: str,
    numer_norm: str,
    bank: str | None,
    waluta: str | None,
    rodzaj: str | None,
    zrodlo: str,
    zrodlo_dzien: str | None,
    domyslny: int,
    od: str | None,
    do: str | None,
    utworzono: str,
) -> int:
    kursor = conn.execute(
        'INSERT INTO rachunek_bankowy (czyj, nip, nazwa, numer, numer_norm, bank, waluta, rodzaj, zrodlo, '
        'zrodlo_dzien, domyslny, od, "do", utworzono) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (czyj, nip, nazwa, numer, numer_norm, bank, waluta, rodzaj, zrodlo, zrodlo_dzien, domyslny, od, do, utworzono),
    )
    return int(kursor.lastrowid or 0)


def zdejmij_domyslny(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE rachunek_bankowy SET domyslny = 0 WHERE domyslny = 1")


def ustaw_domyslny(conn: sqlite3.Connection, rachunek_id: int) -> None:
    conn.execute("UPDATE rachunek_bankowy SET domyslny = 1 WHERE id = ?", (rachunek_id,))


def ustaw_dane(conn: sqlite3.Connection, rachunek_id: int, nazwa: str, waluta: str) -> None:
    conn.execute("UPDATE rachunek_bankowy SET nazwa = ?, waluta = ? WHERE id = ?", (nazwa, waluta, rachunek_id))


def wycofaj(conn: sqlite3.Connection, rachunek_id: int, dzien: str, powod: str) -> int:
    kursor = conn.execute(
        "UPDATE rachunek_bankowy SET wycofano = ?, powod_wycofania = ? WHERE id = ? AND wycofano IS NULL",
        (dzien, powod, rachunek_id),
    )
    return kursor.rowcount


def przywroc(conn: sqlite3.Connection, rachunek_id: int) -> int:
    kursor = conn.execute(
        "UPDATE rachunek_bankowy SET wycofano = NULL, powod_wycofania = NULL WHERE id = ? AND wycofano IS NOT NULL",
        (rachunek_id,),
    )
    return kursor.rowcount
