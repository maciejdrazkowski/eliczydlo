"""Dane zwolnienia dochodu ze strefy (SSE) i z decyzji o wsparciu (PSI): miesiące objęte decyzją, kwoty i wynik."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class PodstawaZwolnienia(Enum):
    SSE = auto()
    PSI = auto()


class RodzajPomocy(Enum):
    INWESTYCJA = auto()
    PRACA = auto()


@dataclass(frozen=True, slots=True)
class KwotyMiesiaca:
    """Kwoty całej firmy za miesiąc z ewidencji. `podatek_zwolniony` to kwota po zdyskontowaniu według rozporządzenia o pomocy."""

    przychod: Decimal
    koszty: Decimal
    podatek_zwolniony: Decimal
    na_terenie_z_decyzji: bool
    obejscie_prawa: bool


@dataclass(frozen=True, slots=True)
class MiesiacInwestycji:
    poczatek: date
    koniec: date
    # False: miesiąc przed pytanym okresem, liczy się tylko do limitu pomocy.
    w_okresie: bool
    udzial_licznik: int
    udzial_mianownik: int
    # None: użytkownik nie wpisał miesiąca.
    kwoty: KwotyMiesiaca | None


@dataclass(frozen=True, slots=True)
class DaneZwolnieniaInwestycji:
    dzien_wszczecia: date
    dzien_wydania: date
    dzien_konca: date
    # Termin zakończenia inwestycji albo początek kosztów pracy; None przy decyzji wydanej przed 2027.
    dzien_startu_pomocy: date | None
    rodzaj_pomocy: RodzajPomocy
    dzien_utraty: date | None
    miesiace: tuple[MiesiacInwestycji, ...]
    # None: nie wpisano pomocy pozostałej na 1 stycznia.
    pomoc_na_poczatek_roku: Decimal | None


@dataclass(frozen=True, slots=True)
class DochodZwolniony:
    podstawa: PodstawaZwolnienia
    przychod: Decimal
    koszty: Decimal
    dochod: Decimal
