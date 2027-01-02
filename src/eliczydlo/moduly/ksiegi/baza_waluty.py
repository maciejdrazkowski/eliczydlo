"""Tabela wyceny walut: odczyt wierszy wyceny, czynności wyceny na dzień i obrotów wyniku z dekretów.

Zapisy idzie przez `silnik.baza.zapis`, a ten moduł tylko czyta.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

type _SurowyWiersz = tuple[int, int | None, str | None, str, int | None, int | None]
type _SurowyObrot = tuple[str, str, str, int]


@dataclass(frozen=True, slots=True)
class WierszWyceny:
    id: int
    rozrachunek_id: int | None
    konto: str | None
    dzien: date
    dekret_wyceny_id: int | None
    dekret_odwrocenia_id: int | None


# Kolumny w kolejności `WierszWyceny`.
_WYCENA = "id, rozrachunek_id, konto, dzien, dekret_wyceny_id, dekret_odwrocenia_id"


def wycena(conn: sqlite3.Connection, wycena_id: int) -> WierszWyceny | None:
    wiersz: _SurowyWiersz | None = conn.execute(
        f"SELECT {_WYCENA} FROM wycena_zobowiazania WHERE id = ?", (wycena_id,)
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def cofnieta(conn: sqlite3.Connection, wycena_id: int) -> bool:
    # Cofnięcie to wiersz z `cofa_id` na wycenie, więc wycena cofnięta ma ten wiersz.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM wycena_zobowiazania WHERE cofa_id = ?", (wycena_id,)
    ).fetchone()
    return wiersz is not None


def czynna(conn: sqlite3.Connection, rozrachunek_id: int | None, konto: str | None, dzien: date) -> bool:
    # `IS` porównuje także NULL, bo wycena rozrachunku nie ma konta, a wycena rachunku nie ma rozrachunku.
    wiersz: tuple[int] | None = conn.execute(
        "SELECT 1 FROM wycena_zobowiazania AS w "
        "WHERE w.rozrachunek_id IS ? AND w.konto IS ? AND w.dzien = ? AND w.cofa_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM wycena_zobowiazania AS c WHERE c.cofa_id = w.id)",
        (rozrachunek_id, konto, dzien.isoformat()),
    ).fetchone()
    return wiersz is not None


def data_ujecia(conn: sqlite3.Connection, dekret_id: int) -> date:
    wiersz: tuple[str] = conn.execute("SELECT data_ujecia FROM dekret WHERE id = ?", (dekret_id,)).fetchone()
    return date.fromisoformat(wiersz[0])


def obroty_wyniku(conn: sqlite3.Connection, od: date, do: date) -> tuple[_SurowyObrot, ...]:
    # Dekrety wyceny i odwrócenia razem z ich stornami. Storno ma `koryguje_id` na dekret, więc wchodzi do tego samego korzenia.
    # Wiersz cofnięcia kopiuje numery dekretów, więc tylko wiersze bez `cofa_id` wchodzą do korzeni, inaczej liczyłyby się dwa razy.
    # Zwraca rolę, typ salda konta, stronę zapisu i kwotę w groszach; znak i podział na przychody i koszty robi usługa.
    wiersze: list[_SurowyObrot] = conn.execute(
        "WITH korzenie(dekret_id, rola) AS ("
        "SELECT dekret_wyceny_id, 'wycena' FROM wycena_zobowiazania "
        "WHERE dekret_wyceny_id IS NOT NULL AND cofa_id IS NULL "
        "UNION ALL "
        "SELECT dekret_odwrocenia_id, 'odwrocenie' FROM wycena_zobowiazania "
        "WHERE dekret_odwrocenia_id IS NOT NULL AND cofa_id IS NULL) "
        "SELECT ko.rola, k.typ_salda, z.strona, z.kwota_gr "
        "FROM dekret AS d "
        "JOIN korzenie AS ko ON ko.dekret_id = COALESCE(d.koryguje_id, d.id) "
        "JOIN zapis AS z ON z.dekret_id = d.id "
        "JOIN konto AS k ON k.id = z.konto_id "
        "WHERE k.rodzaj = 'WYNIKOWE' AND d.data_ujecia BETWEEN ? AND ? "
        "ORDER BY d.id, z.id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple(wiersze)


def _wiersz(w: _SurowyWiersz) -> WierszWyceny:
    return WierszWyceny(
        id=w[0],
        rozrachunek_id=w[1],
        konto=w[2],
        dzien=date.fromisoformat(w[3]),
        dekret_wyceny_id=w[4],
        dekret_odwrocenia_id=w[5],
    )

