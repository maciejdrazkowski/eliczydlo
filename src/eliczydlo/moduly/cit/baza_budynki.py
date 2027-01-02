"""SQL tabeli `cit_budynek_miesiac`. Tylko te funkcje czytają i zapisują tabelę.

Powierzchnia idzie w setnych metra, a wartość w groszach, bo baza nie trzyma ułamków. Wiersz czynny nie ma cofnięcia,
a cofnięcie to osobny wiersz z `cofa_id`, który powtarza dane cofanego wiersza.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from eliczydlo.moduly.cit.dane_budynki import Budynek
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import z_groszy
from eliczydlo.silnik.okres import Okres

# Wiersz tak jak go zwraca SELECT z `_KOLUMNY`: id, nazwa, wartość w groszach, trzy powierzchnie w setnych, zwolnienie.
type _Surowy = tuple[int, str, int, int, int, int, int]

_KOLUMNY = (
    "b.id, b.nazwa, b.wartosc_poczatkowa_gr, b.powierzchnia_setne, b.powierzchnia_oddana_setne, "
    "b.powierzchnia_spoleczna_setne, b.zwolniony_program"
)
_CZYNNY = "b.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_budynek_miesiac c WHERE c.cofa_id = b.id)"


@dataclass(frozen=True, slots=True)
class ZapisBudynku:
    """Budynek już przeliczony na jednostki bazy: grosze i setne metra."""

    nazwa: str
    wartosc_gr: int
    powierzchnia_setne: int
    oddana_setne: int
    spoleczna_setne: int
    zwolniony: bool


def czynne(conn: sqlite3.Connection, od: date) -> tuple[tuple[int, Budynek], ...]:
    """Budynki czynne za miesiąc, z numerem wiersza, żeby dało się je cofnąć."""
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_budynek_miesiac b WHERE b.od = ? AND {_CZYNNY} ORDER BY b.id",
        (od.isoformat(),),
    ).fetchall()
    return tuple((wiersz[0], _budynek(wiersz)) for wiersz in wiersze)


def dodaj(conn: sqlite3.Connection, okres: Okres, b: ZapisBudynku, teraz: datetime) -> int:
    kursor = conn.execute(
        'INSERT INTO cit_budynek_miesiac (od, "do", nazwa, wartosc_poczatkowa_gr, powierzchnia_setne, '
        "powierzchnia_oddana_setne, powierzchnia_spoleczna_setne, zwolniony_program, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            okres.od.isoformat(),
            okres.do.isoformat(),
            b.nazwa,
            b.wartosc_gr,
            b.powierzchnia_setne,
            b.oddana_setne,
            b.spoleczna_setne,
            int(b.zwolniony),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def cofnij(conn: sqlite3.Connection, wiersz_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza dane cofanego, żeby dziennik nie zależał od starszego wiersza.
    kursor = conn.execute(
        'INSERT INTO cit_budynek_miesiac (od, "do", nazwa, wartosc_poczatkowa_gr, powierzchnia_setne, '
        "powierzchnia_oddana_setne, powierzchnia_spoleczna_setne, zwolniony_program, cofa_id, powod_cofniecia, "
        "utworzono) "
        'SELECT od, "do", nazwa, wartosc_poczatkowa_gr, powierzchnia_setne, powierzchnia_oddana_setne, '
        "powierzchnia_spoleczna_setne, zwolniony_program, id, ?, ? FROM cit_budynek_miesiac WHERE id = ?",
        (powod, chwila_utc(teraz), wiersz_id),
    )
    return int(kursor.lastrowid or 0)


def _budynek(wiersz: _Surowy) -> Budynek:
    _, nazwa, wartosc_gr, powierzchnia_setne, oddana_setne, spoleczna_setne, zwolniony = wiersz
    return Budynek(
        nazwa=nazwa,
        wartosc_poczatkowa=z_groszy(wartosc_gr),
        powierzchnia=_z_setnych(powierzchnia_setne),
        powierzchnia_oddana=_z_setnych(oddana_setne),
        powierzchnia_spoleczna=_z_setnych(spoleczna_setne),
        zwolniony_program=bool(zwolniony),
    )


def _z_setnych(setne: int) -> Decimal:
    return Decimal(setne).scaleb(-2)
