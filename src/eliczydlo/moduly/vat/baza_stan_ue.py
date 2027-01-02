"""SQL pozycji wydanej informacji VAT-UE. Odczyt tylko: zapis wiersza wykonuje wydanie deklaracji."""

from __future__ import annotations

import sqlite3

from eliczydlo.moduly.vat.dane_stan_ue import GrupaUe, WierszUe

_KOLUMNY = "grupa, kraj, nr_kontrahenta, trojstronna, nr_zastapionego, powrot, wartosc_gr"


def _zlote(grosze: int) -> int:
    # Wartość w VAT-UE jest w całych złotych, więc zapis z groszami to błąd zapisu.
    if grosze % 100:
        raise ValueError("Wartość pozycji VAT-UE zapisana z groszami to błąd programu.")
    return grosze // 100


def pozycje(conn: sqlite3.Connection, deklaracja_id: int) -> tuple[WierszUe, ...]:
    wiersze: list[tuple[str, str, str, int, str | None, int | None, int | None]] = conn.execute(
        f"SELECT {_KOLUMNY} FROM deklaracja_vat_ue_pozycja WHERE deklaracja_id = ? ORDER BY id",
        (deklaracja_id,),
    ).fetchall()
    return tuple(
        WierszUe(
            grupa=GrupaUe(grupa),
            kraj=kraj,
            numer=numer,
            trojstronna=trojstronna == 1,
            wartosc=None if wartosc_gr is None else _zlote(wartosc_gr),
            nr_zastapionego=nr_zastapionego,
            powrot=None if powrot is None else powrot == 1,
        )
        for grupa, kraj, numer, trojstronna, nr_zastapionego, powrot, wartosc_gr in wiersze
    )
