"""SQL kartoteki umorzeń zaległości: dopisanie, odczyt czynnych wpisów i wycofanie. Zapisy idą tylko przez te funkcje."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.dane_umorzenie import Umorzenie, ZapiszUmorzenie, ZrodloUmorzenia
from eliczydlo.silnik.baza.chwila import chwila_utc
from eliczydlo.silnik.kwoty import na_grosze, z_groszy

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Umorzenie = tuple[int, str, str, int | None, str, str, int, int]

_KOLUMNY = "id, zobowiazanie, okres, osoba_id, zrodlo, skutek, naleznosc_gr, odsetki_gr"


def dodaj_umorzenie(conn: sqlite3.Connection, p: ZapiszUmorzenie, okres: str, osoba_id: int | None, teraz: datetime) -> int:
    kursor = conn.execute(
        "INSERT INTO umorzenie_zaleglosci (zobowiazanie, okres, osoba_id, zrodlo, skutek, naleznosc_gr, odsetki_gr, "
        "uwagi, utworzono) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            p.zobowiazanie.value,
            okres,
            osoba_id,
            p.zrodlo.value,
            p.skutek.isoformat(),
            na_grosze(p.naleznosc),
            na_grosze(p.odsetki),
            p.uwagi,
            chwila_utc(teraz),
        ),
    )
    return int(kursor.lastrowid or 0)


def czynne_umorzenia(
    conn: sqlite3.Connection, zobowiazanie: Zobowiazanie67a, okres: str, osoba_id: int | None
) -> tuple[Umorzenie, ...]:
    # Brak wspólnika to 0 w indeksie, więc firma i JDG szukają tych samych umorzeń.
    wiersze: list[_Umorzenie] = conn.execute(
        f"SELECT {_KOLUMNY} FROM umorzenie_zaleglosci "
        "WHERE zobowiazanie = ? AND okres = ? AND ifnull(osoba_id, 0) = ifnull(?, 0) AND wycofano IS NULL ORDER BY id",
        (zobowiazanie.value, okres, osoba_id),
    ).fetchall()
    return tuple(_umorzenie(wiersz) for wiersz in wiersze)


def wczytaj_umorzenie(conn: sqlite3.Connection, umorzenie_id: int) -> Umorzenie | None:
    wiersz: _Umorzenie | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM umorzenie_zaleglosci WHERE id = ? AND wycofano IS NULL", (umorzenie_id,)
    ).fetchone()
    return None if wiersz is None else _umorzenie(wiersz)


def wycofaj_umorzenie(conn: sqlite3.Connection, umorzenie_id: int, powod: str, teraz: datetime) -> None:
    # Kartoteka zostaje w bazie, więc wycofanie to tylko ustawienie znacznika i powodu.
    conn.execute(
        "UPDATE umorzenie_zaleglosci SET wycofano = ?, powod_wycofania = ? WHERE id = ?",
        (chwila_utc(teraz), powod, umorzenie_id),
    )


def _umorzenie(wiersz: _Umorzenie) -> Umorzenie:
    (id_, zobowiazanie, okres, osoba_id, zrodlo, skutek, naleznosc, odsetki) = wiersz
    return Umorzenie(
        id=id_,
        zobowiazanie=Zobowiazanie67a(zobowiazanie),
        okres=okres,
        osoba_id=osoba_id,
        zrodlo=ZrodloUmorzenia(zrodlo),
        skutek=date.fromisoformat(skutek),
        naleznosc=z_groszy(naleznosc),
        odsetki=z_groszy(odsetki),
    )
