"""SQL wysyłki kopii: wybór udanego zrzutu i NIP podmiotu. Wpisy kopii zapisuje `baza.py`."""

from __future__ import annotations

import sqlite3

from eliczydlo.moduly.rdzen.baza import wpis_kopii
from eliczydlo.moduly.rdzen.dane import RodzajKopii, WpisKopii


def zrzut_udany(conn: sqlite3.Connection, wpis_id: int) -> WpisKopii | None:
    """Udany zrzut o podanym numerze albo `None`, gdy wpis jest innego rodzaju, nieudany albo go nie ma."""
    wiersz: tuple[int] | None = conn.execute(
        "SELECT id FROM kopia_zapasowa WHERE id = ? AND rodzaj = ? AND udane = 1",
        (wpis_id, RodzajKopii.ZRZUT.value),
    ).fetchone()
    return None if wiersz is None else wpis_kopii(conn, wpis_id)


def nip_podmiotu(conn: sqlite3.Connection) -> str:
    """NIP firmy otwartej przez połączenie. Brak podmiotu w otwartej firmie to błąd programu."""
    wiersz: tuple[str] | None = conn.execute("SELECT nip FROM podmiot WHERE id = 1").fetchone()
    if wiersz is None:
        raise ValueError("Firma nie ma podmiotu, więc ścieżka kopii nie ma NIP-u. To błąd programu.")
    return wiersz[0]
