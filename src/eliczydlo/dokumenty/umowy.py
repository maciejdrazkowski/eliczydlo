"""Rejestr umów i polis z terminem wygaśnięcia (migracja 0044).

Warstwa domenowa — sam odczyt i sam zapis wiersza `umowa`. Plik umowy
(skan, PDF) nie jest tu znany inaczej niż przez `dokument_id`: kopię i
wpis w rejestrze dokumentów robi `uslugi.dokumenty.zarejestruj_kopie`,
decyzje i transakcję — `uslugi.umowy`."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date

from eliczydlo.core.db import wymagany_lastrowid

RODZAJE: tuple[str, ...] = ("umowa", "polisa")


@dataclass(frozen=True)
class Umowa:
    id: int
    rodzaj: str
    nazwa: str
    kontrahent: str | None
    numer: str | None
    #: Ostatni dzień obowiązywania; `None` wyłącznie dla umowy zapisanej
    #: jawnie jako bezterminowa (CHECK migracji 0044).
    data_wygasniecia: date | None
    dokument_id: int | None
    uwagi: str | None
    #: Dzień zamknięcia (`umowy zamknij`, migracja 0048); `None` — umowa
    #: otwarta, Skrzynka o niej mówi.
    zamknieta_dnia: date | None = None


_KOLUMNY = (
    "id, rodzaj, nazwa, kontrahent, numer, data_wygasniecia, dokument_id, uwagi, "
    "zamknieta_dnia"
)


def _z_wiersza(w: tuple) -> Umowa:
    return Umowa(
        id=int(w[0]),
        rodzaj=w[1],
        nazwa=w[2],
        kontrahent=w[3],
        numer=w[4],
        data_wygasniecia=None if w[5] is None else date.fromisoformat(w[5]),
        dokument_id=None if w[6] is None else int(w[6]),
        uwagi=w[7],
        zamknieta_dnia=None if w[8] is None else date.fromisoformat(w[8]),
    )


def zapisz(
    conn: sqlite3.Connection,
    *,
    rodzaj: str,
    nazwa: str,
    data_wygasniecia: date | None,
    kontrahent: str | None = None,
    numer: str | None = None,
    dokument_id: int | None = None,
    uwagi: str | None = None,
) -> int:
    kursor = conn.execute(
        "INSERT INTO umowa (rodzaj, nazwa, kontrahent, numer, data_wygasniecia, "
        "bezterminowa, dokument_id, uwagi) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rodzaj,
            nazwa,
            kontrahent,
            numer,
            None if data_wygasniecia is None else data_wygasniecia.isoformat(),
            1 if data_wygasniecia is None else 0,
            dokument_id,
            uwagi,
        ),
    )
    return wymagany_lastrowid(kursor)


def po_id(conn: sqlite3.Connection, umowa_id: int) -> Umowa | None:
    wiersz = conn.execute(f"SELECT {_KOLUMNY} FROM umowa WHERE id = ?", (umowa_id,)).fetchone()
    return None if wiersz is None else _z_wiersza(tuple(wiersz))


def zamknij(conn: sqlite3.Connection, umowa_id: int, *, dnia: date) -> None:
    conn.execute(
        "UPDATE umowa SET zamknieta_dnia = ? WHERE id = ?", (dnia.isoformat(), umowa_id)
    )


def lista(conn: sqlite3.Connection) -> list[Umowa]:
    """Wszystkie umowy: najpierw te z datą, od najbliższego wygaśnięcia,
    bezterminowe na końcu."""
    return [
        _z_wiersza(tuple(w))
        for w in conn.execute(
            f"SELECT {_KOLUMNY} FROM umowa "
            "ORDER BY data_wygasniecia IS NULL, data_wygasniecia, id"
        )
    ]


def wygasajace(conn: sqlite3.Connection, *, przed: date) -> list[Umowa]:
    """Umowy otwarte (niezamknięte), których ostatni dzień obowiązywania
    wypada przed `przed` — także te, które już wygasły: wygasła umowa
    nie znika z ostrzeżeń."""
    return [
        _z_wiersza(tuple(w))
        for w in conn.execute(
            f"SELECT {_KOLUMNY} FROM umowa "
            "WHERE zamknieta_dnia IS NULL AND data_wygasniecia < ? "
            "ORDER BY data_wygasniecia, id",
            (przed.isoformat(),),
        )
    ]
