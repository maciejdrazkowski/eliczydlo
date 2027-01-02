"""SQL podatków lokalnych. Wpis jest kartoteką: nie kasuje się, zmienia się tylko `wycofano`.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.rdzen.dane_podatek_lokalny import DokumentLokalny, PodatekLokalny, WpisLokalny
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import z_groszy

type _Wiersz = tuple[int, str, int, str, str | None, int]

_KOLUMNY = "id, podatek, rok, dokument, gmina, kwota_gr"


def wstaw(
    conn: sqlite3.Connection,
    teraz: datetime,
    podatek: PodatekLokalny,
    rok: int,
    dokument: DokumentLokalny,
    gmina: str,
    kwota_gr: int,
) -> int:
    kursor = conn.execute(
        "INSERT INTO podatek_lokalny (podatek, rok, dokument, gmina, kwota_gr, utworzono) VALUES (?, ?, ?, ?, ?, ?)",
        (podatek.value, rok, dokument.value, gmina, kwota_gr, chwila_utc(teraz)),
    )
    wiersz_id = kursor.lastrowid
    if wiersz_id is None:
        raise RuntimeError("SQLite nie podał numeru wstawionego podatku lokalnego.")
    return wiersz_id


def czynne(conn: sqlite3.Connection) -> tuple[WpisLokalny, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM podatek_lokalny WHERE wycofano IS NULL ORDER BY rok, id"
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def czynny(conn: sqlite3.Connection, wpis_id: int) -> WpisLokalny | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM podatek_lokalny WHERE id = ? AND wycofano IS NULL", (wpis_id,)
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def popraw(conn: sqlite3.Connection, wpis_id: int, dokument: DokumentLokalny, gmina: str, kwota_gr: int) -> None:
    conn.execute(
        "UPDATE podatek_lokalny SET dokument = ?, gmina = ?, kwota_gr = ? WHERE id = ?",
        (dokument.value, gmina, kwota_gr, wpis_id),
    )


def wycofaj(conn: sqlite3.Connection, wpis_id: int, teraz: datetime) -> None:
    conn.execute("UPDATE podatek_lokalny SET wycofano = ? WHERE id = ?", (chwila_utc(teraz), wpis_id))


def _wpis(wiersz: _Wiersz) -> WpisLokalny:
    wpis_id, podatek, rok, dokument, gmina, kwota_gr = wiersz
    return WpisLokalny(
        id=wpis_id,
        podatek=PodatekLokalny(podatek),
        rok=rok,
        dokument=DokumentLokalny(dokument),
        gmina=gmina,
        kwota=z_groszy(kwota_gr),
    )

