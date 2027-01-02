"""SQL rozstrzygnięć duplikatów: czynne odpowiedzi, wstawienie i cofnięcie.

Funkcje nie otwierają transakcji i nie piszą do dziennika, bo robi to usługa.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.rdzen import baza_dokumenty
from eliczydlo.moduly.rdzen.dane_duplikaty import Rozstrzygniecie, WierszRozstrzygniecia
from eliczydlo.silnik.baza.zapis import cofnij as cofnij_wiersz
from eliczydlo.silnik.baza.zapis import dodaj_zapis

# Cofnięcie to osobny wiersz z `cofa_id`, więc odpowiedź jest czynna, dopóki nikt jej nie cofnął.
_CZYNNE = "r.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM rozstrzygniecie_duplikatu c WHERE c.cofa_id = r.id)"
_KOLUMNY = "r.id, r.dokument_a_id, r.dokument_b_id, r.rozstrzygniecie, r.utworzono"

_Wiersz = tuple[int, int, int, str, str]


def _wiersz(wiersz: _Wiersz) -> WierszRozstrzygniecia:
    id_, dokument_a_id, dokument_b_id, rozstrzygniecie, utworzono = wiersz
    return WierszRozstrzygniecia(
        id=id_,
        dokument_a_id=dokument_a_id,
        dokument_b_id=dokument_b_id,
        rozstrzygniecie=Rozstrzygniecie(rozstrzygniecie),
        utworzono=datetime.fromisoformat(utworzono),
    )


def czynne_id_dokumentow(conn: sqlite3.Connection) -> tuple[int, ...]:
    """Numery wszystkich czynnych dokumentów, także UPO. Czynność bierze z definicji `baza_dokumenty.czynny`."""
    wiersze: list[tuple[int]] = conn.execute("SELECT id FROM dokument WHERE wycofano IS NULL ORDER BY id").fetchall()
    return tuple(dokument_id for (dokument_id,) in wiersze if baza_dokumenty.czynny(conn, dokument_id) is not None)


def czynne(conn: sqlite3.Connection) -> tuple[WierszRozstrzygniecia, ...]:
    wiersze: list[_Wiersz] = conn.execute(
        f"SELECT {_KOLUMNY} FROM rozstrzygniecie_duplikatu r WHERE {_CZYNNE} ORDER BY r.id"
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def czynne_dla_pary(conn: sqlite3.Connection, dokument_a_id: int, dokument_b_id: int) -> WierszRozstrzygniecia | None:
    """Czynna odpowiedź dla pary, gdzie `dokument_a_id` jest mniejszy. Pusta, gdy pary nie rozstrzygnięto."""
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM rozstrzygniecie_duplikatu r "
        f"WHERE r.dokument_a_id = ? AND r.dokument_b_id = ? AND {_CZYNNE}",
        (dokument_a_id, dokument_b_id),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def czynne_po_id(conn: sqlite3.Connection, rozstrzygniecie_id: int) -> WierszRozstrzygniecia | None:
    """Czynna odpowiedź o tym numerze. Cofnięta albo będąca wierszem cofnięcia to `None`."""
    wiersz: _Wiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM rozstrzygniecie_duplikatu r WHERE r.id = ? AND {_CZYNNE}",
        (rozstrzygniecie_id,),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def wstaw(
    conn: sqlite3.Connection,
    teraz: datetime,
    dokument_a_id: int,
    dokument_b_id: int,
    rozstrzygniecie: Rozstrzygniecie,
) -> int:
    return dodaj_zapis(
        conn,
        "rozstrzygniecie_duplikatu",
        {
            "dokument_a_id": dokument_a_id,
            "dokument_b_id": dokument_b_id,
            "rozstrzygniecie": rozstrzygniecie.value,
        },
        teraz=teraz,
    )


def cofnij(conn: sqlite3.Connection, rozstrzygniecie_id: int, powod: str, teraz: datetime) -> int:
    return cofnij_wiersz(conn, "rozstrzygniecie_duplikatu", rozstrzygniecie_id, powod=powod, teraz=teraz)
