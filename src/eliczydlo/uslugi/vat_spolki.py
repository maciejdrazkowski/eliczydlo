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

from eliczydlo.bledy import PodatkiError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.podatki import status_vat as podatki_status_vat
from eliczydlo.rejestr_vat import model as rv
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


def popraw(
    cfg: Konfiguracja,
    conn: sqlite3.Connection,
    *,
    kontekst: Kontekst,
    obowiazuje_od: date,
    status_vat: str,
    podstawa: str,
    powod: str,
    nowy_od: date | None = None,
) -> int:
    """Poprawia status i podstawę wpisu kartoteki, którego okres zaczyna się `obowiazuje_od`.
    `nowy_od` przesuwa początek (błędną datę) ostatniego okresu. Przesunięcie zmienia dni poprzedniego
    okresu, więc granicą odmowy jest wcześniejsza z obu dat.
    Odmawia okresu rozliczonego: tak samo jak wiersz rejestru VAT, okres, który niesie złożony
    JPK za swój miesiąc albo późniejszy, zmienia się tylko poza programem. Odmowa jest przed zapisem."""
    wymagaj_ksiegi_handlowe(cfg)
    with operacja(conn, kontekst):
        poczatek = obowiazuje_od if nowy_od is None else min(obowiazuje_od, nowy_od)
        for okres in podatki_status_vat.kartoteka_spolki(conn):
            if okres.obowiazuje_od != obowiazuje_od:
                continue
            miesiac = f"{poczatek.year:04d}-{poczatek.month:02d}"
            if rv.jpk_zlozony_od(conn, miesiac):
                raise PodatkiError(
                    f"Okres statusu VAT spółki od {obowiazuje_od.isoformat()} jest już rozliczony: "
                    f"za {miesiac} albo za późniejszy miesiąc złożono JPK, który go niesie. "
                    "Program nie zmienia okresu w złożonym pliku. Korektę składa się poza programem.",
                    kod="podatki.status_vat_spolki_rozliczony",
                )
        return podatki_status_vat.popraw_spolki(
            conn,
            obowiazuje_od=obowiazuje_od,
            status_vat=status_vat,
            podstawa=podstawa,
            powod=powod,
            nowy_od=nowy_od,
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
    elif status == podatki_profil.status_vat_z_configu(cfg):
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
