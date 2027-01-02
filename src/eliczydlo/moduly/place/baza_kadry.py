"""SQL zwolnień z art. 21 PIT. Reguł tu nie ma, sprawdza je usługa. Wiersz nie znika: wycofanie wpisuje datę.

Zwolnienie wiąże się z pierwszym oknem umowy (`umowa_nr`), więc przeżywa aneksy tej samej umowy.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.place.dane_kadry import DodajZwolnienie
from eliczydlo.silnik.baza.chwila import chwila_utc

_TABELA = "umowa_zwolnienie_art21"
_KOLUMNY = (
    'id, umowa_placowa_id, punkt, stosuj, rok_od, rok_do, od, "do", data_oswiadczenia, wycofano, utworzono'
)
_KONIEC_SWIATA = "9999-12-31"

type _SurowyWiersz = tuple[
    int, int, str, int, int | None, int | None, str, str | None, str, str | None, str
]


@dataclass(frozen=True, slots=True)
class WierszZwolnienia:
    id: int
    umowa_placowa_id: int
    punkt: str
    stosuj: int
    rok_od: int | None
    rok_do: int | None
    od: str
    do: str | None
    data_oswiadczenia: str
    wycofano: str | None
    utworzono: str


def dodaj(conn: sqlite3.Connection, teraz: datetime, p: DodajZwolnienie) -> int:
    kursor = conn.execute(
        'INSERT INTO umowa_zwolnienie_art21 (umowa_placowa_id, punkt, stosuj, rok_od, rok_do, od, "do", '
        "data_oswiadczenia, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.umowa_id,
            p.punkt.name.lower(),
            int(p.stosuj),
            p.rok_od,
            p.rok_do,
            p.od.isoformat(),
            _iso(p.do),
            p.data_oswiadczenia.isoformat(),
            chwila_utc(teraz),
        ),
    )
    if kursor.lastrowid is None:
        raise RuntimeError(f"Wstawienie do {_TABELA} nie zwróciło numeru wiersza.")
    return kursor.lastrowid


def wiersz(conn: sqlite3.Connection, zwolnienie_id: int) -> WierszZwolnienia | None:
    surowy: _SurowyWiersz | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM {_TABELA} WHERE id = ?", (zwolnienie_id,)
    ).fetchone()
    return None if surowy is None else WierszZwolnienia(*surowy)


def czynne(conn: sqlite3.Connection, umowa_id: int, dzien: date) -> tuple[WierszZwolnienia, ...]:
    """Niewycofane wiersze umowy, których okres obejmuje dzień. `do` puste znaczy do odwołania."""
    wiersze: list[_SurowyWiersz] = conn.execute(
        f'SELECT {_KOLUMNY} FROM {_TABELA} WHERE umowa_placowa_id = ? AND wycofano IS NULL '
        'AND od <= ? AND COALESCE("do", ?) >= ? ORDER BY id',
        (umowa_id, dzien.isoformat(), _KONIEC_SWIATA, dzien.isoformat()),
    ).fetchall()
    return tuple(WierszZwolnienia(*surowy) for surowy in wiersze)


def wycofaj(conn: sqlite3.Connection, teraz: datetime, zwolnienie_id: int) -> None:
    conn.execute(
        f"UPDATE {_TABELA} SET wycofano = ? WHERE id = ? AND wycofano IS NULL",
        (chwila_utc(teraz), zwolnienie_id),
    )


def _iso(dzien: date | None) -> str | None:
    return None if dzien is None else dzien.isoformat()
