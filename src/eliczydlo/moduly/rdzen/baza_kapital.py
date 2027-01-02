"""SQL tabeli `zmiana_kapitalu`: stan początkowy, sumy zmian po punkcie wyjścia i cofnięcie stanu.

Funkcje nie otwierają transakcji i nie piszą do dziennika. Zapisy robi usługa w transakcji.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.rdzen.dane_kapital import RodzajZmianyKapitalu
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze

TABELA = "zmiana_kapitalu"

_STAN = RodzajZmianyKapitalu.STAN_POCZATKOWY.value
_UMORZENIE = RodzajZmianyKapitalu.UMORZENIE.value

type _Surowy = tuple[int, str, int]


@dataclass(frozen=True, slots=True)
class StanPoczatkowy:
    """Niewycofany stan początkowy: numer wpisu, dzień i cały kapitał w groszach."""

    id: int
    dzien: date
    kapital_gr: int


def wstaw_stan(conn: sqlite3.Connection, teraz: datetime, dzien: date, kapital: Decimal) -> int:
    # Stan początkowy nie ma uchwały ani obliczenia, a jego wpis do księgi jest od razu, bo to stan, nie zmiana.
    kursor = conn.execute(
        "INSERT INTO zmiana_kapitalu (rodzaj, uchwala_id, dzien, zmiana_gr, nominal_umorzony_gr, ogloszono, wpisano,"
        " zdarzenie_id, obliczenie_id, wycofano, powod_wycofania, utworzono)"
        " VALUES (?, NULL, ?, ?, NULL, NULL, ?, NULL, NULL, NULL, NULL, ?)",
        (_STAN, dzien.isoformat(), na_grosze(kapital), dzien.isoformat(), chwila_utc(teraz)),
    )
    if kursor.lastrowid is None:
        raise RuntimeError("SQLite nie zwrócił numeru wpisu kapitału.")
    return kursor.lastrowid


def ostatni_stan(conn: sqlite3.Connection, dzien: date) -> StanPoczatkowy | None:
    """Najnowszy niewycofany stan nie późniejszy niż dzień. Przy tym samym dniu wygrywa późniejszy wpis."""
    wiersz: _Surowy | None = conn.execute(
        "SELECT id, dzien, zmiana_gr FROM zmiana_kapitalu"
        " WHERE rodzaj = ? AND wycofano IS NULL AND dzien <= ? ORDER BY dzien DESC, id DESC LIMIT 1",
        (_STAN, dzien.isoformat()),
    ).fetchone()
    return None if wiersz is None else _stan(wiersz)


def czynny_stan(conn: sqlite3.Connection, wpis_id: int) -> StanPoczatkowy | None:
    wiersz: _Surowy | None = conn.execute(
        "SELECT id, dzien, zmiana_gr FROM zmiana_kapitalu WHERE id = ? AND rodzaj = ? AND wycofano IS NULL",
        (wpis_id, _STAN),
    ).fetchone()
    return None if wiersz is None else _stan(wiersz)


def wycofaj_stan(conn: sqlite3.Connection, teraz: datetime, wpis_id: int, powod: str) -> None:
    kursor = conn.execute(
        "UPDATE zmiana_kapitalu SET wycofano = ?, powod_wycofania = ? WHERE id = ? AND rodzaj = ? AND wycofano IS NULL",
        (chwila_utc(teraz), powod, wpis_id, _STAN),
    )
    if kursor.rowcount != 1:
        raise RuntimeError(f"Stanu kapitału {wpis_id} nie wycofano, bo nie jest czynny.")


def suma_zmian(conn: sqlite3.Connection, po: date, do: date) -> int:
    """Suma zmian kapitału w groszach wpisanych po dniu `po` i nie później niż `do`, bez wycofanych."""
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(zmiana_gr), 0) FROM zmiana_kapitalu"
        " WHERE wycofano IS NULL AND wpisano > ? AND wpisano <= ?",
        (po.isoformat(), do.isoformat()),
    ).fetchone()
    return wiersz[0]


def suma_umorzen_z_zysku(conn: sqlite3.Connection, po: date, do: date) -> int:
    """Nominał umorzonych udziałów z czystego zysku w groszach, wpisany po dniu `po` i nie później niż `do`."""
    wiersz: tuple[int] = conn.execute(
        "SELECT COALESCE(SUM(nominal_umorzony_gr), 0) FROM zmiana_kapitalu"
        " WHERE rodzaj = ? AND zmiana_gr = 0 AND wycofano IS NULL AND wpisano > ? AND wpisano <= ?",
        (_UMORZENIE, po.isoformat(), do.isoformat()),
    ).fetchone()
    return wiersz[0]


def _stan(wiersz: _Surowy) -> StanPoczatkowy:
    wpis_id, dzien, kapital_gr = wiersz
    return StanPoczatkowy(id=wpis_id, dzien=date.fromisoformat(dzien), kapital_gr=kapital_gr)
