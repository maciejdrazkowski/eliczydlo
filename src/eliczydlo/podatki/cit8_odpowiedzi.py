"""Odpowiedzi człowieka na pola CIT-8 bez źródła w programie (tabela `cit8_odpowiedz`).

Czysty odczyt, bez zapisu: zapis z dziennikiem zdarzeń robi `uslugi.cit8`. Ten
moduł jest w `podatki`, bo rozliczenie zaliczek (`podatki.cit`) też czyta
odpowiedź o zwolnieniu z art. 25 ust. 11–16, a warstwa domenowa nie importuje usług.

Wartość: '1' = tak, '2' = nie. Przy polach TWybor1 (w schemacie tylko wartość 1)
'2' znaczy „nie wpisuj pozycji”. Potwierdzenia braku zdarzeń w blokach ('blok_*')
to '1'."""

from __future__ import annotations

import sqlite3

#: Pola, które człowiek wpisuje przed eksportem. Brak któregokolwiek to odmowa z listą.
POLA_WYMAGANE_DO_EKSPORTU: tuple[str, ...] = (
    "P_20",
    "P_26_korzysta",
    "P_26_utracil",
    "P_33",
    "P_35",
    "P_315",
    "P_316",
    "P_317",
    "P_318",
    "P_320",
    "P_321",
    "zyski_kapitalowe",
    "blok_wolne",
    "blok_doliczenia",
    "blok_1994",
)


def odpowiedz(conn: sqlite3.Connection, *, rok: int, pole: str) -> str | None:
    """Wartość odpowiedzi na `pole` za `rok` albo `None`, gdy człowiek jeszcze nie odpowiedział."""
    wiersz = conn.execute(
        "SELECT wartosc FROM cit8_odpowiedz WHERE rok = ? AND pole = ?", (rok, pole)
    ).fetchone()
    return None if wiersz is None else str(wiersz[0])


def odpowiedzi(conn: sqlite3.Connection, *, rok: int) -> dict[str, str]:
    """Wszystkie odpowiedzi za `rok`, pole -> wartość. Pusty słownik to brak odpowiedzi."""
    return {
        str(pole): str(wartosc)
        for pole, wartosc in conn.execute(
            "SELECT pole, wartosc FROM cit8_odpowiedz WHERE rok = ? ORDER BY pole", (rok,)
        ).fetchall()
    }


def brakujace(conn: sqlite3.Connection, *, rok: int) -> tuple[str, ...]:
    """Pola z `POLA_WYMAGANE_DO_EKSPORTU`, na które za `rok` nie ma odpowiedzi."""
    dane = odpowiedzi(conn, rok=rok)
    return tuple(pole for pole in POLA_WYMAGANE_DO_EKSPORTU if pole not in dane)


def zwolnienie_z_zaliczek(conn: sqlite3.Connection, *, rok: int) -> bool:
    """Czy za `rok` podatnik korzysta ze zwolnienia z zaliczek na starcie (art. 25 ust. 11–16)."""
    return odpowiedz(conn, rok=rok, pole="P_26_korzysta") == "1"
