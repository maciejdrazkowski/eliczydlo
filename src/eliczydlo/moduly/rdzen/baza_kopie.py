"""SQL listy kopii: najnowsza próba danego rodzaju, udane zrzuty i cele, do których kopia doszła."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from eliczydlo.moduly.rdzen.baza import _KOLUMNY, _wpis
from eliczydlo.moduly.rdzen.dane import RodzajKopii, WpisKopii

if TYPE_CHECKING:
    from eliczydlo.silnik.kontekst import Kontekst

# Usługa wysyłki zapisuje w dzienniku cele, do których kopia doszła, także przy nieudanej próbie.
# Wpis wysyłki w tabeli nie ma pola na cel, więc lista czyta cele z tego zapisu.
OPERACJA_WYNIKU_WYSYLKI = "rdzen.kopia_wyslij_wynik"
# Zamiar idzie do dziennika przed siecią. Bez wyniku po nim wysyłka została przerwana i nie wiadomo, co doszło.
OPERACJA_ZAMIARU_WYSYLKI = "rdzen.kopia_wyslij_zamiar"


def ostatnia_proba_kopii(k: Kontekst, rodzaj: RodzajKopii) -> WpisKopii | None:
    """Najnowszy wpis danego rodzaju, także nieudany. Czyta jeden wiersz, nie całą historię."""
    wiersz: tuple[object, ...] | None = k.conn.execute(
        f"SELECT {_KOLUMNY} FROM kopia_zapasowa WHERE rodzaj = ? ORDER BY id DESC LIMIT 1",
        (rodzaj.value,),
    ).fetchone()
    return None if wiersz is None else _wpis(wiersz)


def zrzuty_udane(conn: sqlite3.Connection) -> tuple[WpisKopii, ...]:
    """Udane zrzuty od najstarszego. Nieudany zrzut nie ma pliku, więc lista go nie pokazuje."""
    wiersze: list[tuple[object, ...]] = conn.execute(
        f"SELECT {_KOLUMNY} FROM kopia_zapasowa WHERE rodzaj = ? AND udane = 1 ORDER BY id",
        (RodzajKopii.ZRZUT.value,),
    ).fetchall()
    return tuple(_wpis(wiersz) for wiersz in wiersze)


def zamiary_bez_wyniku(conn: sqlite3.Connection) -> frozenset[int]:
    """Numery kopii, których wysyłka zapisała zamiar, ale nie zapisała wyniku."""
    wiersze: list[tuple[int]] = conn.execute(
        "SELECT z.wiersz_id FROM dziennik_zdarzen AS z "
        "WHERE z.tabela = 'kopia_zapasowa' AND z.operacja = ? AND NOT EXISTS ("
        "SELECT 1 FROM dziennik_zdarzen AS w WHERE w.id_polecenia = z.id_polecenia AND w.operacja = ?)",
        (OPERACJA_ZAMIARU_WYSYLKI, OPERACJA_WYNIKU_WYSYLKI),
    ).fetchall()
    return frozenset(wiersz[0] for wiersz in wiersze)


def ostatnie_pliki_przerwane(conn: sqlite3.Connection, zamiar: str, wynik: str) -> bool:
    """Czy ostatni zamiar wysyłki plików nie ma wyniku. Wtedy nie wiadomo, które katalogi doszyły do celów.

    Nazwy zapisów podaje wołający, bo one leżą w usłudze plików, a ta czyta dziennik kopii.
    """
    wiersz = conn.execute(
        "SELECT 1 FROM dziennik_zdarzen AS z WHERE z.operacja = ? AND z.id = "
        "(SELECT MAX(id) FROM dziennik_zdarzen WHERE operacja = ?) AND NOT EXISTS ("
        "SELECT 1 FROM dziennik_zdarzen AS w WHERE w.id_polecenia = z.id_polecenia AND w.operacja = ?)",
        (zamiar, zamiar, wynik),
    ).fetchone()
    return wiersz is not None


def wysylki_celow(conn: sqlite3.Connection) -> tuple[tuple[str | None, str | None], ...]:
    """Pary (nazwa pliku, zapis wyniku) dla każdej próby wysyłki, od najstarszej."""
    wiersze: list[tuple[str | None, str | None]] = conn.execute(
        "SELECT k.nazwa_pliku, d.po_json FROM dziennik_zdarzen AS d "
        "JOIN kopia_zapasowa AS k ON k.id = d.wiersz_id "
        "WHERE d.tabela = 'kopia_zapasowa' AND d.operacja = ? AND k.rodzaj = ? ORDER BY d.id",
        (OPERACJA_WYNIKU_WYSYLKI, RodzajKopii.WYSYLKA.value),
    ).fetchall()
    return tuple(wiersze)

