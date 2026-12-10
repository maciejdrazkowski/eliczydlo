"""Zasiłek chorobowy zgłaszany w ZUSRSA kodem i okresem, bez listy płac.

Dwa tory: zasiłek wypłacany przez ZUS (płatnik do 20 ubezpieczonych, art. 61 ust. 1 pkt 2 lit. a)
nie ma dni ani kwoty w ZUSRSA (migracja 0090); zasiłek wypłacany przez płatnika (ponad 20) ma dni
(III.B p5) i kwotę (III.B p6) z `place.zasilki`, a DRA rozlicza kwotę ze składek (migracja 0091).
Oba tory są poza `nieobecnosc_listy_plac`: zasiłek nie jest wynagrodzeniem płatnika. Klucz to
miesiąc należności, tak jak u nieobecności listy (daty zasiłku leżą w tym miesiącu); plik DRA
z tym miesiącem idzie w miesiącu wypłaty. Odmowy i reguły są w `uslugi.place`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

_KOLUMNY = (
    "id, umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota, "
    "pobiera_wynagrodzenie, rodzaj_opieki, wariant_wniosku"
)


@dataclass(frozen=True)
class ZasilekZus:
    id: int
    umowa_id: int
    miesiac_naleznosci: str
    kod_swiadczenia: str
    okres_od: date
    okres_do: date
    #: Dni zasiłkowe (III.B p5) i kwota (III.B p6); oba puste dla zasiłku wypłacanego przez ZUS.
    liczba_dni: int | None
    kwota: Decimal | None
    #: Czy płatnik dopisuje wynagrodzenie od tego zasiłku (DRA V.02); zawsze False dla zasiłku z ZUS.
    pobiera_wynagrodzenie: bool
    #: Rodzaj opieki (312, art. 32 ust. 1 ustawy zasiłkowej); None dla pozostałych kodów.
    rodzaj_opieki: str | None
    #: Wariant wysokości (311 i 319, art. 31 ust. 1-3); None dla pozostałych kodów.
    wariant_wniosku: str | None


def _z_wiersza(w: tuple) -> ZasilekZus:
    return ZasilekZus(
        id=w[0],
        umowa_id=w[1],
        miesiac_naleznosci=w[2],
        kod_swiadczenia=w[3],
        okres_od=date.fromisoformat(w[4]),
        okres_do=date.fromisoformat(w[5]),
        liczba_dni=w[6],
        kwota=None if w[7] is None else Decimal(w[7]),
        pobiera_wynagrodzenie=bool(w[8]),
        rodzaj_opieki=w[9],
        wariant_wniosku=w[10],
    )


def wstaw(
    conn: sqlite3.Connection,
    *,
    umowa_id: int,
    miesiac_naleznosci: str,
    kod_swiadczenia: str,
    okres_od: date,
    okres_do: date,
    liczba_dni: int | None,
    kwota: Decimal | None,
    pobiera_wynagrodzenie: bool,
    rodzaj_opieki: str | None,
    wariant_wniosku: str | None,
) -> int:
    kursor = conn.execute(
        "INSERT INTO nieobecnosc_zus_rsa "
        "(umowa_placowa_id, miesiac_naleznosci, kod_swiadczenia, okres_od, okres_do, liczba_dni, kwota, "
        "pobiera_wynagrodzenie, rodzaj_opieki, wariant_wniosku) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            umowa_id,
            miesiac_naleznosci,
            kod_swiadczenia,
            okres_od.isoformat(),
            okres_do.isoformat(),
            liczba_dni,
            None if kwota is None else str(kwota),
            int(pobiera_wynagrodzenie),
            rodzaj_opieki,
            wariant_wniosku,
        ),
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


def dla_umowy_w_roku(conn: sqlite3.Connection, umowa_id: int, rok: int) -> tuple[ZasilekZus, ...]:
    """Zasiłki umowy z pierwszego do ostatniego dnia roku kalendarzowego (limit art. 33 ust. 1-2)."""
    wiersze = conn.execute(
        f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa "
        "WHERE umowa_placowa_id = ? AND miesiac_naleznosci LIKE ? ORDER BY id",
        (umowa_id, f"{rok:04d}-%"),
    ).fetchall()
    return tuple(_z_wiersza(w) for w in wiersze)


def odczytaj(conn: sqlite3.Connection, zasilek_id: int) -> ZasilekZus | None:
    w = conn.execute(f"SELECT {_KOLUMNY} FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,)).fetchone()
    return None if w is None else _z_wiersza(w)


def usun(conn: sqlite3.Connection, zasilek_id: int) -> None:
    conn.execute("DELETE FROM nieobecnosc_zus_rsa WHERE id = ?", (zasilek_id,))
