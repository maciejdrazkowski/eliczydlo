"""Dane księgi udziałów: wspólnicy, objęcie, zbycie, cofnięcie ruchu i lista wspólników spółki z o.o.

Kwoty w polach `Decimal` są w złotych z groszami. Baza trzyma je w groszach, a zamienia je `baza_ksiega_udzialow`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class FormaZbycia(Enum):
    PODPISY_POSWIADCZONE = "podpisy_poswiadczone"
    AKT_NOTARIALNY = "akt_notarialny"
    WZORZEC_S24 = "wzorzec_s24"
    ZWYKLA_PISEMNA = "zwykla_pisemna"


class RodzajRuchu(Enum):
    OBJECIE = "objecie"
    NABYCIE = "nabycie"
    ZBYCIE = "zbycie"
    UMORZENIE = "umorzenie"
    ZMIANA_WARTOSCI = "zmiana_wartosci"


@dataclass(frozen=True, slots=True)
class DaneZbycia:
    forma: FormaZbycia
    umowa_z_wzorca: bool
    dzien_umowy: date
    dzien_zawiadomienia: date | None
    dowod: bool
    liczba: int
    posiadane: int


@dataclass(frozen=True, slots=True)
class DodajUdzialowca:
    nazwa: str
    osoba_fizyczna: bool
    # Kartoteka osób; None to osoba prawna albo osoba spoza kartoteki.
    osoba_id: int | None
    adres: str


@dataclass(frozen=True, slots=True)
class PowiazUdzialowca:
    udzialowiec_id: int
    osoba_id: int


@dataclass(frozen=True, slots=True)
class WycofajUdzialowca:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ObjecieUdzialow:
    udzialowiec_id: int
    liczba: int
    wartosc_nominalna: Decimal
    cena_objecia: Decimal
    glosow_na_udzial: int
    mnoznik_dywidendy: Decimal
    uprzywilejowanie_likwidacja: bool


@dataclass(frozen=True, slots=True)
class ObejmijUdzialy:
    dzien: date
    jeden_udzial_na_wspolnika: bool
    pozycje: tuple[ObjecieUdzialow, ...]


@dataclass(frozen=True, slots=True)
class ZbyjUdzialy:
    zbywca_id: int
    nabywca_id: int
    forma: FormaZbycia
    dzien_umowy: date
    dzien_zawiadomienia: date | None
    dowod: bool
    liczba: int
    wartosc_nominalna: Decimal
    glosow_na_udzial: int
    mnoznik_dywidendy: Decimal
    uprzywilejowanie_likwidacja: bool


@dataclass(frozen=True, slots=True)
class CofnijRuch:
    ruch_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class StanUdzialow:
    udzialowiec_id: int
    osoba_id: int | None
    nazwa: str
    osoba_fizyczna: bool
    liczba: int
    wartosc_nominalna: Decimal
    uprzywilejowanie_glos: bool
    uprzywilejowanie_dywidenda: bool
    uprzywilejowanie_likwidacja: bool
    glosow_na_udzial: int
    mnoznik_dywidendy: Decimal
    # Udziały własne spółki: pomijają je podział zysku i podatek u źródła.
    to_spolka: bool


@dataclass(frozen=True, slots=True)
class PokazWspolnikow:
    dzien: date


@dataclass(frozen=True, slots=True)
class WierszWspolnikow:
    # Numer wspólnika z księgi, czyli `udzialowiec_id`.
    id: int
    nazwa: str
    liczba: int
    wartosc_nominalna: Decimal
    razem: Decimal
    glosy: int


@dataclass(frozen=True, slots=True)
class ListaWspolnikow:
    wiersze: tuple[WierszWspolnikow, ...]
    uwagi: tuple[str, ...]
    kapital: Decimal | None
    # Zdania o zastawach i użytkowaniach obowiązujących na dzień, po jednym na obciążenie.
    obciazenia: tuple[str, ...]
