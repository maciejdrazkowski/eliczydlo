"""Kartoteka statusu VAT spółki z o.o. — zapis i odczyt przez bramę formy.

Kartoteka `profil_vat_spolki` (migracja 0093) jest tylko dla podmiotu, który
prowadzi księgi handlowe (`cfg.rodzaj_ksiegi`). Brama `wymagaj_ksiegi_handlowe`
stoi W USŁUDZE, przed jakimkolwiek zapisem albo odczytem: JDG dostaje odmowę,
zanim program dotknie bazy (reguła 8, lista w `test_architektura.py`).

Odczyt statusu VAT na dzień dla obu form idzie przez
`podatki.status_vat.na_dzien`, bez tej bramy: tam nie ma rozgałęzienia.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki.status_vat import OkresVat
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja


def ustal(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    status_vat: str,
    podstawa: str,
) -> int:
    """Zapisuje kartotekę statusu VAT spółki obowiązującą od `obowiazuje_od`.
    Odmawia JDG przed zapisem."""
    wymagaj_ksiegi_handlowe(cfg)
    with operacja(conn, kontekst):
        return podatki_status_vat.ustal_spolki(
            conn,
            obowiazuje_od=obowiazuje_od,
            status_vat=status_vat,
            podstawa=podstawa,
        )


def lista(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[OkresVat, ...]:
    """Okresy kartoteki statusu VAT spółki, od najstarszego. Odmawia JDG:
    kartoteka spółki nie jest jego kartoteką (jego status jest w profilu)."""
    wymagaj_ksiegi_handlowe(cfg)
    return podatki_status_vat.kartoteka_spolki(conn)
