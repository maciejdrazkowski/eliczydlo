"""Pamięć odczytu na jedno wywołanie.

Przeliczenie (np. zaległości) pyta o te same tabele wiele razy, raz na każdy miesiąc albo dzień. Tabela, która w czasie
jednego przeliczenia się nie zmienia (profile, kartoteki VAT, ubezpieczeni), czyta się raz: `raz` trzyma wynik w pamięci
tylko w bloku `na_wywolanie()`. Poza blokiem `raz` po prostu czyta, więc wynik zawsze jest ten sam.

Blok nie wykrywa zapisów. Wołający w bloku tylko czyta; `zaleglosci` jest czystym odczytem, a jego test
zapisu to pilnuje.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

T = TypeVar("T")

_pamiec: ContextVar[dict[tuple[Any, Hashable], Any] | None] = ContextVar("pamiec_odczytu", default=None)


@contextmanager
def na_wywolanie() -> Iterator[None]:
    """Włącza pamięć na czas jednego wywołania. Zagnieżdżone bloki używają pamięci zewnętrznego."""
    if _pamiec.get() is not None:
        yield
        return
    token = _pamiec.set({})
    try:
        yield
    finally:
        _pamiec.reset(token)


def raz(conn: Any, klucz: Hashable, czytaj: Callable[[], T]) -> T:
    """Wynik `czytaj()` dla tego połączenia i klucza. W bloku `na_wywolanie()` liczy się raz, poza nim zawsze."""
    pamiec = _pamiec.get()
    if pamiec is None:
        return czytaj()
    pelny = (conn, klucz)
    if pelny not in pamiec:
        pamiec[pelny] = czytaj()
    wynik: T = pamiec[pelny]
    return wynik
