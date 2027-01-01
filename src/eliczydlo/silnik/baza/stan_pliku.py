"""Stan bazy firmy przed otwarciem strony: czy czeka na aktualizację albo trafia na ekran awaryjny.

Strona nie zna kodów SQLite, więc sprawdzenie pliku zostaje tutaj, a strona dostaje tylko stan.
"""

from __future__ import annotations

import sqlite3
from enum import Enum, auto
from pathlib import Path

from eliczydlo.silnik.baza import oczekujace_migracje, otworz
from eliczydlo.silnik.odmowa import Odmowa

# Kody SQLite z `sqlite3.Error.sqlite_errorcode & 0xFF`: zajęta, uszkodzona.
_SQLITE_ZAJETA = frozenset({5, 6})
_SQLITE_USZKODZONA = frozenset({11, 26})


class StanBazy(Enum):
    AKTUALNA = auto()
    DO_AKTUALIZACJI = auto()
    AWARIA = auto()


def stan_bazy(plik: Path) -> StanBazy:
    """Bada bazę tylko do odczytu. Zajęta, uszkodzona, nowsza albo nieotwieralna baza to awaria.

    Inny błąd SQLite nie jest rozpoznany, więc idzie dalej jako wyjątek programu.
    """
    try:
        conn = otworz(plik, tylko_odczyt=True)
    except sqlite3.Error:
        return StanBazy.AWARIA
    try:
        oczekuje = oczekujace_migracje(conn)
    except sqlite3.Error as blad:
        if blad.sqlite_errorcode & 0xFF in _SQLITE_ZAJETA | _SQLITE_USZKODZONA:
            return StanBazy.AWARIA
        raise
    except Odmowa:
        # Baza nowsza niż program albo za stara biblioteka SQLite: nie wolno jej aktualizować.
        return StanBazy.AWARIA
    finally:
        conn.close()
    return StanBazy.DO_AKTUALIZACJI if oczekuje else StanBazy.AKTUALNA
