"""Tabela `konto_pozycja`: odczyt i zapis przypisań kont do pozycji. Reguł i odmów tu nie ma."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from eliczydlo.moduly.ksiegi.dane_pozycje import StronaPrzypisania, Uklad

# Wiersz tak jak zwraca SELECT z `_KOLUMNY`.
type _Surowy = tuple[int, int, str, str, str, str | None, int]

_KOLUMNY = "id, konto_id, uklad, strona, pozycja, pozycja_po_12, powiazana"


@dataclass(frozen=True, slots=True)
class WierszPozycji:
    id: int
    konto_id: int
    uklad: Uklad
    strona: StronaPrzypisania
    pozycja: str
    pozycja_po_12: str | None
    powiazana: bool


def aktywne(conn: sqlite3.Connection, konto_id: int) -> tuple[WierszPozycji, ...]:
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM konto_pozycja WHERE konto_id = ? AND wycofano IS NULL ORDER BY id",
        (konto_id,),
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def aktywne_wszystkie(conn: sqlite3.Connection) -> tuple[WierszPozycji, ...]:
    wiersze: list[_Surowy] = conn.execute(
        f"SELECT {_KOLUMNY} FROM konto_pozycja WHERE wycofano IS NULL ORDER BY id"
    ).fetchall()
    return tuple(_wiersz(wiersz) for wiersz in wiersze)


def aktywny_w_parze(
    conn: sqlite3.Connection, konto_id: int, uklad: Uklad, strona: StronaPrzypisania
) -> WierszPozycji | None:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM konto_pozycja WHERE konto_id = ? AND uklad = ? AND strona = ? AND wycofano IS NULL",
        (konto_id, uklad.name, strona.name),
    ).fetchone()
    return None if wiersz is None else _wiersz(wiersz)


def wczytaj(conn: sqlite3.Connection, wiersz_id: int) -> WierszPozycji:
    wiersz: _Surowy | None = conn.execute(
        f"SELECT {_KOLUMNY} FROM konto_pozycja WHERE id = ?", (wiersz_id,)
    ).fetchone()
    if wiersz is None:
        # Wiersz zapisany w tej samej transakcji zawsze wraca, więc brak to błąd programu.
        raise ValueError(f"Przypisanie {wiersz_id} zapisane w transakcji nie wraca z bazy.")
    return _wiersz(wiersz)


def dodaj(
    conn: sqlite3.Connection,
    konto_id: int,
    uklad: Uklad,
    strona: StronaPrzypisania,
    pozycja: str,
    pozycja_po_12: str | None,
    powiazana: bool,
    teraz: str,
) -> int:
    kursor = conn.execute(
        "INSERT INTO konto_pozycja (konto_id, uklad, strona, pozycja, pozycja_po_12, powiazana, utworzono) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (konto_id, uklad.name, strona.name, pozycja, pozycja_po_12, int(powiazana), teraz),
    )
    return int(kursor.lastrowid or 0)


def wycofaj(conn: sqlite3.Connection, wiersz_id: int, teraz: str) -> None:
    conn.execute("UPDATE konto_pozycja SET wycofano = ? WHERE id = ?", (teraz, wiersz_id))


def _wiersz(wiersz: _Surowy) -> WierszPozycji:
    id_, konto_id, uklad, strona, pozycja, po_12, powiazana = wiersz
    return WierszPozycji(
        id=id_,
        konto_id=konto_id,
        uklad=Uklad[uklad],
        strona=StronaPrzypisania[strona],
        pozycja=pozycja,
        pozycja_po_12=po_12,
        powiazana=powiazana == 1,
    )
