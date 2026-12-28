"""Jeden odczyt: wynik czystej funkcji liczony raz w obrębie bloku, dopóki baza się nie zmieni.

Skrzynka pracy pyta o ten sam miesiąc i tę samą fakturę z kilku źródeł. Bez pamięci każde pytanie od nowa
czyta te same tabele. `jeden_odczyt(conn)` otwiera blok, a `raz(klucz, licz)` pamięta wynik albo wyjątek
funkcji `licz` na czas tego bloku.

Pamięć jest ważna tylko wtedy, gdy od otwarcia bloku nie zmienił się poziom transakcji ani liczba zmian na
połączeniu. Po każdym zapisie na tym połączeniu, także w głębszej transakcji i po wycofaniu, `raz` woła `licz` bez pamięci
i niczego nie zapisuje. Dzięki temu wynik sprzed zapisu na tym połączeniu nie wraca. Zapisów innego połączenia ani zmian plików blok nie widzi, więc ma obejmować jeden odczyt, bez czekania na użytkownika i sieć.

Klucz to krotka, której drugi element to `id(conn)`. Inne połączenie niż połączenie bloku dostaje wynik
prosto z `licz`, bo jego odczyty nie należą do tego bloku.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Generator, Hashable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, TypeVar, cast

from eliczydlo.core.transakcja import glebokosc

T = TypeVar("T")


@dataclass
class _Blok:
    conn: sqlite3.Connection
    glebokosc_otwarcia: int
    zmiany_otwarcia: int
    # Wpis to `(True, wynik)` albo `(False, wyjątek)`, żeby wyjątek wrócił tym samym obiektem.
    wyniki: dict[tuple[Hashable, ...], tuple[bool, Any]] = field(default_factory=dict)


_BLOK: ContextVar[_Blok | None] = ContextVar("eliczydlo_odczyt_blok", default=None)


def _wazny(blok: _Blok) -> bool:
    """Pamięć bloku wolno użyć tylko na tym samym poziomie transakcji i przy niezmienionej liczbie zmian."""
    return glebokosc(blok.conn) == blok.glebokosc_otwarcia and blok.conn.total_changes == blok.zmiany_otwarcia


@contextmanager
def jeden_odczyt(conn: sqlite3.Connection) -> Generator[None]:
    """Blok, w którym `raz` pamięta wyniki dla `conn`.

    Zagnieżdżony blok tego samego połączenia używa zewnętrznego. Blok innego połączenia otwiera własny
    i po wyjściu przywraca poprzedni."""
    zewnetrzny = _BLOK.get()
    if zewnetrzny is not None and zewnetrzny.conn is conn:
        yield
        return
    blok = _Blok(conn=conn, glebokosc_otwarcia=glebokosc(conn), zmiany_otwarcia=conn.total_changes)
    token = _BLOK.set(blok)
    try:
        yield
    finally:
        _BLOK.reset(token)


def raz(klucz: tuple[Hashable, ...], licz: Callable[[], T]) -> T:
    """Wynik `licz()` dla `klucz`, pamiętany w bloku `jeden_odczyt`.

    Poza blokiem, dla innego połączenia niż połączenie bloku i gdy baza jest już zmieniona, zwraca `licz()`
    bez pamięci. Wyjątek z `licz()` też trafia do pamięci, a kolejne wywołanie rzuca ten sam obiekt."""
    blok = _BLOK.get()
    if blok is None or klucz[1] != id(blok.conn) or not _wazny(blok):
        return licz()
    if klucz in blok.wyniki:
        czy_wynik, wartosc = blok.wyniki[klucz]
        if czy_wynik:
            return cast(T, wartosc)
        raise wartosc
    try:
        wynik = licz()
    except BaseException as awaria:
        if _wazny(blok):
            blok.wyniki[klucz] = (False, awaria)
        raise
    if _wazny(blok):
        blok.wyniki[klucz] = (True, wynik)
    return wynik
