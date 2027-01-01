"""Kopia całej bazy SQLite z jednej chwili, która nie wisi przy zajętej bazie.

`Connection.backup` przy bazie zablokowanej przez inny proces ponawia próby bez końca i nie słucha
`busy_timeout`. Dlatego najpierw otwieramy transakcję odczytu na źródle. Jej zajęcie słucha `busy_timeout`,
więc przy zajętej bazie wychodzi `sqlite3.OperationalError` po czasie. Dopóki transakcja trwa, rollback
journal nie zatwierdzi cudzego zapisu, a w trybie WAL odczyt widzi jedną migawkę, więc kopia jest spójna.
"""

from __future__ import annotations

import errno
import sqlite3
from contextlib import closing
from pathlib import Path

from eliczydlo.silnik.baza import otworz

# Ile czekamy na zajęcie bazy, zanim uznamy ją za zajętą. Ten sam rząd co domyślny `busy_timeout` programu.
LIMIT_ZAJECIA_MS = 5000
# `EDQUOT` nie istnieje na każdej platformie, więc bierze się go tylko tam, gdzie jest.
_BRAK_MIEJSCA = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})


def skopiuj_baze(zrodlo: sqlite3.Connection, cel: Path, *, limit_ms: int = LIMIT_ZAJECIA_MS) -> None:
    """Zapisuje całą bazę `zrodlo` do nowego pliku `cel` jako stan z jednej chwili.

    Zajęta baza zgłasza `sqlite3.OperationalError` po `limit_ms`, a plik `cel` wtedy nie zostaje.
    `busy_timeout` połączenia `zrodlo` wraca do wartości sprzed wywołania.
    Połączenie nie może mieć otwartej transakcji, bo jej zakończenie wycofałoby ją po cichu.
    """
    if zrodlo.in_transaction:
        raise ValueError("Kopia bazy w otwartej transakcji to błąd programu.")
    poprzedni = zrodlo.execute("PRAGMA busy_timeout").fetchone()[0]
    zrodlo.execute(f"PRAGMA busy_timeout = {int(limit_ms)}")
    try:
        _kopiuj_z_migawki(zrodlo, cel)
    except BaseException:
        cel.unlink(missing_ok=True)
        raise
    finally:
        zrodlo.execute(f"PRAGMA busy_timeout = {int(poprzedni)}")


def _kopiuj_z_migawki(zrodlo: sqlite3.Connection, cel: Path) -> None:
    zrodlo.execute("BEGIN")
    try:
        # Pierwszy odczyt zajmuje migawkę. To tu czeka się na `busy_timeout`, a nie w `backup`.
        zrodlo.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        with closing(otworz(cel)) as kopia:
            zrodlo.backup(kopia)
    finally:
        # Także po nieudanym odczycie transakcja jest otwarta, więc zwalnia ją zawsze ROLLBACK.
        zrodlo.execute("ROLLBACK")


def czy_brak_miejsca(blad: BaseException) -> bool:
    """Czy błąd to brak miejsca na dysku: ENOSPC albo EDQUOT systemu albo SQLITE_FULL z SQLite."""
    if isinstance(blad, OSError):
        return blad.errno in _BRAK_MIEJSCA
    # Błąd zgłoszony przez sam moduł Pythona, a nie przez SQLite, nie ma kodu.
    kod: int | None = getattr(blad, "sqlite_errorcode", None)
    return isinstance(blad, sqlite3.Error) and kod is not None and kod & 0xFF == sqlite3.SQLITE_FULL
