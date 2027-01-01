"""Zapisuje `eliczydlo/przeniesienie/stary_schemat.tsv` ze świeżej bazy starego programu.

Baza powstaje od zera w katalogu tymczasowym, migracjami starego programu, więc plik
nie zależy od żadnej firmy ani od prawdziwej bazy. Test
`tests/przeniesienie/test_przeniesienie_stary_schemat.py` pilnuje, że plik jest zgodny
z tym, co daje świeża baza.
"""

import sqlite3
import sys
import tempfile
from pathlib import Path

from eliczydlo.core.db import migruj
from eliczydlo.przeniesienie.zrodlo import STARY_SCHEMAT, ZNACZNIK_MIGRACJI, Schemat, schemat


def swiezy_schemat() -> Schemat:
    """Schemat bazy, którą stary program zakłada i migruje od zera."""
    with tempfile.TemporaryDirectory() as katalog:
        conn = sqlite3.connect(Path(katalog) / "swieza.db")
        try:
            migruj(conn)
            return schemat(conn)
        finally:
            # Połączenie zamknięte przed usunięciem katalogu, bo Windows nie kasuje otwartego pliku.
            conn.close()


def tekst_wzorca(wzorzec: Schemat) -> str:
    linie = ["tabela|kolumna|typ"]
    linie += [f"{k.tabela}|{k.nazwa}|{k.typ}" for k in wzorzec.kolumny]
    linie += [f"{ZNACZNIK_MIGRACJI}|{m}|" for m in sorted(wzorzec.migracje)]
    return "\n".join(linie) + "\n"


def main() -> int:
    STARY_SCHEMAT.write_text(tekst_wzorca(swiezy_schemat()), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
