"""Przychody płatnika za wiersze PIT-8AR: zapis i odczyt kwot z tabeli `pit8ar_przychod`.

Moduł tylko czyta i zapisuje kwoty. Nie liczy podatku (`podatki.pit8ar`) i nie decyduje,
które wiersze są obsługiwane (`podatki.pit8ar.WIERSZE`); to sprawdza usługa `uslugi.place`.
Kwota trzymana jest jako tekst z dwoma miejscami po przecinku, więc odczyt daje ten sam
`Decimal`, który zapisano."""

from __future__ import annotations

import sqlite3
from decimal import Decimal


def zapisz_przychod(
    conn: sqlite3.Connection, rok: int, wiersz: int, miesiac: int, kwota: Decimal
) -> None:
    """Wpisuje kwotę przychodu za wiersz i miesiąc; ponowny zapis tego samego klucza ją zastępuje."""
    conn.execute(
        "INSERT INTO pit8ar_przychod (rok, wiersz, miesiac, kwota) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (rok, wiersz, miesiac) DO UPDATE SET kwota = excluded.kwota",
        (rok, wiersz, miesiac, f"{kwota:.2f}"),
    )


def przychody_roku(conn: sqlite3.Connection, rok: int) -> dict[tuple[int, int], Decimal]:
    """Kwoty przychodu za rok według pary (wiersz, miesiąc); pusty słownik, gdy nic nie wpisano."""
    wiersze = conn.execute(
        "SELECT wiersz, miesiac, kwota FROM pit8ar_przychod WHERE rok = ? ORDER BY wiersz, miesiac",
        (rok,),
    ).fetchall()
    return {(w[0], w[1]): Decimal(w[2]) for w in wiersze}


__all__ = ["przychody_roku", "zapisz_przychod"]
