"""Zasiłek chorobowy wypłacany przez ZUS, zgłaszany w ZUSRSA kodem i okresem.

Osobno od listy płac: zasiłek nie jest wynagrodzeniem płatnika, więc nie ma liczby dni
(RSA III.B p5) ani kwoty (III.B p6) i nie wchodzi do liczenia listy. Klucz to miesiąc
należności, tak jak u nieobecności listy (daty zasiłku leżą w tym miesiącu); plik DRA
z tym miesiącem idzie w miesiącu wypłaty. Tabela `nieobecnosc_zus_rsa` (migracja 0090).
Odmowy i reguły są w `uslugi.place`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

_KOLUMNY = "id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do"


@dataclass(frozen=True)
class ZasilekZus:
    id: int
    umowa_id: int
    miesiac_naleznosci: str
    kod_swiadczenia: str
    okres_od: date
    okres_do: date


def _z_wiersza(w: tuple) -> ZasilekZus:
    return ZasilekZus(
        id=w[0],
        umowa_id=w[1],
        miesiac_naleznosci=w[2],
        kod_swiadczenia=w[3],
        okres_od=date.fromisoformat(w[4]),
        okres_do=date.fromisoformat(w[5]),
    )


def wstaw(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    miesiac_naleznosci: str,
    kod_swiadczenia: str,
    okres_od: date,
    okres_do: date,
) -> int:
    kursor = conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa "
        "(umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do) "
        "VALUES (?, ?, ?, ?, ?)",
        (umowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od.isoformat(), okres_do.isoformat()),
    )
    return int(kursor.lastrowid or 0)


def dla_miesiaca(conn: sqlite3.Connection, miesiac_naleznosci: str) -> tuple[ZasilekZus, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa WHERE miesiac_naleznosci = ? ORDER BY id",
        (miesiac_naleznosci,),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def dla_umowy_w_miesiacu(
    conn: sqlite3.Connection, umowa_id: int, miesiac_naleznosci: str
) -> tuple[ZasilekZus, ...]:
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa "
        "WHERE umowa_placowa_id = ? AND miesiac_naleznosci = ? ORDER BY id",
        (umowa_id, miesiac_naleznosci),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def odczytaj(conn: sqlite3.Connection, zasilek_id: int) -> ZasilekZus | None:
    w = conn.execute(f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,)).fetchone()
    return None if w is None else _z_wiersza(w)


def usun(conn: sqlite3.Connection, zasilek_id: int) -> None:
    conn.execute("DELETE FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,))
