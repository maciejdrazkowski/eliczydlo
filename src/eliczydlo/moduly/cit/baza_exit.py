"""SQL tabeli `cit_exit_skladnik`. Tylko te funkcje czytają i zapisują tabelę.

Składnik trzyma wartości w groszach, bo baza nie trzyma ułamków. Wiersz czynny nie ma cofnięcia, a cofnięcie to osobny
wiersz z `cofa_id`, który powtarza dane cofanego wiersza.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime

from eliczydlo.moduly.cit.dane_exit import CelCzasowy, SkladnikExit
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import z_groszy

# Wiersz tak jak go zwraca SELECT z `_KOLUMNY`: id, dzień, nazwa, dwie wartości w groszach, zostaje, cel, miesiące, zwolnienie.
type _Surowy = tuple[int, str, str, int, int, int, str, int | None, int]

_KOLUMNY = (
    "s.id, s.dzien, s.nazwa, s.wartosc_rynkowa_gr, s.wartosc_podatkowa_gr, s.zostaje_w_polskim_zakladzie, "
    "s.cel_czasowy, s.miesiace_przeniesienia, s.zwolniony_art_24h"
)
_CZYNNY = "s.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM cit_exit_skladnik c WHERE c.cofa_id = s.id)"


@dataclass(frozen=True, slots=True)
class ZapisSkladnika:
    """Składnik już przeliczony na jednostki bazy: grosze i miesiące bez ułamków."""

    dzien: date
    nazwa: str
    wartosc_rynkowa_gr: int
    wartosc_podatkowa_gr: int
    zostaje: bool
    cel: CelCzasowy
    miesiace: int | None
    zwolniony: bool


def czynne(conn: sqlite3.Connection, od: date, do: date) -> tuple[tuple[int, date, SkladnikExit], ...]:
    """Składniki czynne z dni od `od` do `do` włącznie, z numerem wiersza, żeby dało się je cofnąć."""
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM cit_exit_skladnik s WHERE s.dzien BETWEEN ? AND ? AND {_CZYNNY} "
        "ORDER BY s.dzien, s.id",
        (od.isoformat(), do.isoformat()),
    ).fetchall()
    return tuple((wiersz[0], date.fromisoformat(wiersz[1]), _skladnik(wiersz)) for wiersz in wiersze)


def dodaj(conn: sqlite3.Connection, s: ZapisSkladnika, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO cit_exit_skladnik (dzien, nazwa, wartosc_rynkowa_gr, wartosc_podatkowa_gr, "
        "zostaje_w_polskim_zakladzie, cel_czasowy, miesiace_przeniesienia, zwolniony_art_24h, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            s.dzien.isoformat(),
            s.nazwa,
            s.wartosc_rynkowa_gr,
            s.wartosc_podatkowa_gr,
            int(s.zostaje),
            s.cel.name.lower(),
            s.miesiace,
            int(s.zwolniony),
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def cofnij(conn: sqlite3.Connection, wiersz_id: int, powod: str, teraz: datetime) -> int:
    # Wiersz cofający powtarza dane cofanego, żeby dziennik nie zależał od starszego wiersza.
    kursor = conn.execute(
        "INSERT INTO cit_exit_skladnik (dzien, nazwa, wartosc_rynkowa_gr, wartosc_podatkowa_gr, "
        "zostaje_w_polskim_zakladzie, cel_czasowy, miesiace_przeniesienia, zwolniony_art_24h, cofa_id, "
        "powod_cofniecia, utworzono) "
        "SELECT dzien, nazwa, wartosc_rynkowa_gr, wartosc_podatkowa_gr, zostaje_w_polskim_zakladzie, cel_czasowy, "
        "miesiace_przeniesienia, zwolniony_art_24h, id, ?, ? FROM cit_exit_skladnik WHERE id = ?",
        (powod, chwila_utc(teraz), wiersz_id),
    )
    return int(kursor.lastrowid or 0)


def _skladnik(wiersz: _Surowy) -> SkladnikExit:
    _, _, nazwa, rynkowa_gr, podatkowa_gr, zostaje, cel, miesiace, zwolniony = wiersz
    return SkladnikExit(
        nazwa=nazwa,
        wartosc_rynkowa=z_groszy(rynkowa_gr),
        wartosc_podatkowa=z_groszy(podatkowa_gr),
        zostaje_w_polskim_zakladzie=bool(zostaje),
        cel_czasowy=CelCzasowy[cel.upper()],
        miesiace_przeniesienia=miesiace,
        zwolniony_art_24h=bool(zwolniony),
    )

