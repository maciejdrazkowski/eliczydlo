"""Dane kwot dodatkowych zeznania: rodzaje wpisów, wejścia darowizny i zwrotów, polecenia i wyniki operacji."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.pit.dane_zagranica import PodatekZagraniczny


class RodzajKwotyZeznania(Enum):
    # Dochód i podatek z zagranicy dotyczą konkretnego kraju, reszta rodzajów kraju nie ma.
    ZAGRANICA_DOCHOD = auto()
    ZAGRANICA_PODATEK = auto()
    ZAGRANICA_ZWOLNIONY = auto()
    DAROWIZNA_ZAWODOWA = auto()
    ZWROT_OD_DOCHODU = auto()
    ZWROT_OD_PODATKU = auto()
    # Składki zdrowotne z PIT-11 i ZUS, potrzebne do zwrotu niewykorzystanej ulgi na dzieci.
    ZDROWOTNA_PODATNIKA = auto()
    ZDROWOTNA_MALZONKA = auto()


@dataclass(frozen=True, slots=True)
class ZapiszKwoteZeznania:
    rok: int
    # None to właściciel jednoosobowej firmy, a przy spółce cywilnej numer wspólnika.
    wspolnik_id: str | None
    rodzaj: RodzajKwotyZeznania
    # Kraj jest wymagany przy zagranicy i zabroniony przy pozostałych rodzajach.
    kraj: str | None
    kwota: Decimal
    zrodlo: str


@dataclass(frozen=True, slots=True)
class CofnijKwoteZeznania:
    kwota_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazKwotyZeznania:
    rok: int
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class KwotaZeznania:
    id: int
    rodzaj: RodzajKwotyZeznania
    kraj: str | None
    kwota: Decimal
    zrodlo: str


@dataclass(frozen=True, slots=True)
class ListaKwotZeznania:
    # Wynik listy niesie `wiersze`, jak każdy WynikLista.
    wiersze: tuple[KwotaZeznania, ...]


@dataclass(frozen=True, slots=True)
class KwotyZeznania:
    # Kraje z dochodem i podatkiem, po jednym wpisie na kraj.
    kraje: tuple[PodatekZagraniczny, ...]
    # Dochody zwolnione z zagranicy, z podatkiem zero, bo ten dochód nie płaci podatku.
    zwolnione: tuple[PodatekZagraniczny, ...]
    darowizna: Decimal
    zwrot_od_dochodu: Decimal
    zwrot_od_podatku: Decimal
    # None znaczy, że kwoty nie wpisano. Zero jest odpowiedzią, więc nie jest tym samym co brak wpisu.
    zdrowotna_podatnika: Decimal | None
    zdrowotna_malzonka: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneDarowizny:
    kwota: Decimal
    # Dochód po stracie, przed składkami. Od niego liczy się limit darowizny.
    dochod_po_stracie: Decimal


@dataclass(frozen=True, slots=True)
class DaneZwrotow:
    od_dochodu: Decimal
    od_podatku: Decimal
