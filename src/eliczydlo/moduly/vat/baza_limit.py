"""SQL oznaczeń rodzaju sprzedaży w limicie zwolnienia (`vat_sprzedaz_rodzaj`). Bez reguł i bez dziennika."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from eliczydlo.moduly.vat.dane import RodzajCzynnosci
from eliczydlo.silnik.baza.klasy import SqlWartosc
from eliczydlo.silnik.baza.odczyt import sql_czynne
from eliczydlo.silnik.baza.zapis import dodaj_zapis

_OZNACZENIE = "vat_sprzedaz_rodzaj"
_WPIS = "vat_wpis"
# Czynny wiersz decyzji to taki, którego nie cofnięto. Cofnięcie jest osobnym wierszem (jak w rdzen/baza_zapisy).
_CZYNNE = "o.cofa_id IS NULL AND NOT EXISTS (SELECT 1 FROM vat_sprzedaz_rodzaj AS c WHERE c.cofa_id = o.id)"


def oznaczenia(conn: sqlite3.Connection) -> dict[str, RodzajCzynnosci]:
    # Klucz to zrodlo sprzedaży: `faktura:<id>` albo `wpis:<id>:<pole>`, tak jak w odczytach usługi.
    wiersze: list[tuple[int | None, int | None, str | None, str]] = conn.execute(
        f"SELECT o.faktura_sprzedazy_id, o.vat_wpis_id, o.pole, o.rodzaj FROM {_OZNACZENIE} AS o WHERE {_CZYNNE}"
    ).fetchall()
    wynik: dict[str, RodzajCzynnosci] = {}
    for faktura_id, wpis_id, pole, rodzaj in wiersze:
        klucz = f"faktura:{faktura_id}" if faktura_id is not None else f"wpis:{wpis_id}:{pole}"
        wynik[klucz] = RodzajCzynnosci[rodzaj.upper()]
    return wynik


def oznaczenie_czynne(conn: sqlite3.Connection, oznaczenie_id: int) -> bool:
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT o.id FROM {_OZNACZENIE} AS o WHERE o.id = ? AND {_CZYNNE}", (oznaczenie_id,)
    ).fetchone()
    return wiersz is not None


def wpis_ma_pole(conn: sqlite3.Connection, wpis_id: int, pole: str) -> bool:
    # Sprzedaż z wpisu istnieje, gdy czynny wpis ma kwotę w tym polu ewidencji.
    wiersz: tuple[int] | None = conn.execute(
        f"SELECT 1 FROM {sql_czynne(_WPIS)} AS w JOIN vat_wpis_kwota AS k ON k.wpis_id = w.id "
        "WHERE w.id = ? AND k.pole = ?",
        (wpis_id, pole),
    ).fetchone()
    return wiersz is not None


def zapisz_oznaczenie(
    conn: sqlite3.Connection,
    *,
    faktura_id: int | None,
    wpis_id: int | None,
    pole: str | None,
    rodzaj: RodzajCzynnosci,
    teraz: datetime,
) -> int:
    naglowek: dict[str, SqlWartosc] = {
        "faktura_sprzedazy_id": faktura_id,
        "vat_wpis_id": wpis_id,
        "pole": pole,
        "rodzaj": rodzaj.name.lower(),
    }
    return dodaj_zapis(conn, _OZNACZENIE, naglowek, teraz=teraz)
