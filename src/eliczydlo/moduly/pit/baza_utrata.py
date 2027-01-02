"""SQL utraty zwolnienia: wpis utraty, cofnięcie i odczyt czynnych utrat. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

# Czynna utrata to taka, której nie cofa żaden wiersz z `cofa_id`, a inwestycja nie jest wycofana.
_CZYNNA = "w.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM inwestycja_utrata c WHERE c.cofa_id = w.id)"
_INWESTYCJA_CZYNNA = "JOIN inwestycja_zwolniona i ON i.id = w.inwestycja_id AND i.wycofano IS NULL"
_KOLUMNY = (
    "w.id, w.inwestycja_id, w.osoba_id, w.dzien_utraty, w.wplaty_kwartalne, "
    "w.jedna_decyzja_albo_osobne_ksiegi, w.podatek_niezaplacony_gr"
)


@dataclass(frozen=True, slots=True)
class Utrata:
    id: int
    inwestycja_id: int
    # None przy jednoosobowej firmie.
    osoba_id: int | None
    dzien_utraty: date
    wplaty_kwartalne: bool
    jedna_decyzja_albo_osobne_ksiegi: bool
    podatek_niezaplacony: Decimal


_Wiersz = tuple[int, int, int | None, str, int, int, int]


def _utrata(wiersz: _Wiersz) -> Utrata:
    (id_, inwestycja_id, osoba_id, dzien, kwartalne, jedna, podatek_gr) = wiersz
    return Utrata(
        id=id_,
        inwestycja_id=inwestycja_id,
        osoba_id=osoba_id,
        dzien_utraty=date.fromisoformat(dzien),
        wplaty_kwartalne=bool(kwartalne),
        jedna_decyzja_albo_osobne_ksiegi=bool(jedna),
        podatek_niezaplacony=z_groszy(podatek_gr),
    )


def utrata_czynna(conn: sqlite3.Connection, utrata_id: int) -> Utrata | None:
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM inwestycja_utrata w {_INWESTYCJA_CZYNNA} WHERE w.id = ? AND {_CZYNNA}",
        (utrata_id,),
    ).fetchone()
    return None if wiersz is None else _utrata(wiersz)


def utraty_czynne(conn: sqlite3.Connection) -> tuple[Utrata, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM inwestycja_utrata w {_INWESTYCJA_CZYNNA} WHERE {_CZYNNA} "
        "ORDER BY w.dzien_utraty, w.id"
    ).fetchall()
    return tuple(_utrata(wiersz) for wiersz in wiersze)


def dodaj_utrate(
    conn: sqlite3.Connection,
    *,
    inwestycja_id: int,
    osoba_id: int | None,
    dzien_utraty: date,
    wplaty_kwartalne: bool,
    jedna_decyzja_albo_osobne_ksiegi: bool,
    podatek_niezaplacony: Decimal,
    teraz: datetime,
) -> int:
    kursor = conn.execute(
        "INSERT INTO inwestycja_utrata (inwestycja_id, osoba_id, dzien_utraty, wplaty_kwartalne, "
        "jedna_decyzja_albo_osobne_ksiegi, podatek_niezaplacony_gr, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            inwestycja_id,
            osoba_id,
            dzien_utraty.isoformat(),
            int(wplaty_kwartalne),
            int(jedna_decyzja_albo_osobne_ksiegi),
            na_grosze(podatek_niezaplacony),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def cofnij_utrate(conn: sqlite3.Connection, utrata_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza dane utraty, żeby ślad nie zależał od wiersza, który już nie jest czynny.
    kursor = conn.execute(
        "INSERT INTO inwestycja_utrata (inwestycja_id, osoba_id, dzien_utraty, wplaty_kwartalne, "
        "jedna_decyzja_albo_osobne_ksiegi, podatek_niezaplacony_gr, cofa_id, powod_cofniecia, utworzono) "
        "SELECT inwestycja_id, osoba_id, dzien_utraty, wplaty_kwartalne, jedna_decyzja_albo_osobne_ksiegi, "
        "podatek_niezaplacony_gr, id, ?, ? FROM inwestycja_utrata WHERE id = ?",
        (powod, chwila_utc(teraz), utrata_id),
    )
    return int(kursor.lastrowid or 0)
