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
from dataclasses import dataclass
from datetime import date

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.podatki.status_vat import OkresVat
from eliczydlo.uslugi import zwolnienie_vat as uslugi_zwolnienie_vat
from eliczydlo.uslugi.ksiegi_dokumenty import wymagaj_ksiegi_handlowe
from eliczydlo.uslugi.wejscie import operacja


@dataclass(frozen=True)
class DaneKartoteki:
    """Odczyt kartoteki dla okna i strony: wiersze okresów i status na dziś z tej samej
    usługi, co CLI `vat-spolki lista`. `wiersze` to (od, do albo "nadal", status)."""

    wiersze: tuple[tuple[str, str, str], ...]
    status_na_dzien: str
    zrodlo: str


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


def dane(cfg: Konfiguracja, conn: sqlite3.Connection, *, dzisiaj: date) -> DaneKartoteki:
    """Kartoteka i status na `dzisiaj` dla ekranu. Gdy kartoteka nie obejmuje dnia,
    `zrodlo` mówi wprost, że status idzie z `config.toml`, a nie z kartoteki.
    Odmawia JDG przed odczytem."""
    wymagaj_ksiegi_handlowe(cfg)
    okresy = podatki_status_vat.kartoteka_spolki(conn)
    status = uslugi_zwolnienie_vat.status_vat_na_dzien(cfg, conn, dzisiaj)
    if any(okres.obowiazuje(dzisiaj) for okres in okresy):
        zrodlo = f"Status VAT na dziś: {status}. Źródło: kartoteka statusu VAT spółki."
    elif status == cfg.status_vat:
        zrodlo = (
            f"Status VAT na dziś: {status}. Kartoteki statusu VAT spółki na dziś nie ma, "
            "więc obowiązuje status z config.toml ([dzialalnosc] status_vat)."
        )
    else:
        zrodlo = (
            f"Status VAT na dziś: {status}. Kartoteki statusu VAT spółki na dziś nie ma, "
            "a status nie pochodzi z config.toml: zapisz kartotekę od dnia, który go wyjaśnia."
        )
    return DaneKartoteki(
        wiersze=tuple(
            (
                okres.obowiazuje_od.isoformat(),
                "nadal" if okres.obowiazuje_do is None else okres.obowiazuje_do.isoformat(),
                okres.status_vat,
            )
            for okres in okresy
        ),
        status_na_dzien=status,
        zrodlo=zrodlo,
    )


def lista(cfg: Konfiguracja, conn: sqlite3.Connection) -> tuple[OkresVat, ...]:
    """Okresy kartoteki statusu VAT spółki, od najstarszego. Odmawia JDG:
    kartoteka spółki nie jest jego kartoteką (jego status jest w profilu)."""
    wymagaj_ksiegi_handlowe(cfg)
    return podatki_status_vat.kartoteka_spolki(conn)
