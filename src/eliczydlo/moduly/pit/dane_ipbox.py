"""Dane IP Box: prawa własności intelektualnej roku, ich koszty wskaźnika nexus, straty i reszty B+R z lat poprzednich."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ResztaIp:
    # Id wiersza ewidencji IP roku; jeden wiersz może mieć stratę i resztę B+R, a klucze obu są osobne.
    id: int
    # Rok, w którym reszta powstała. Ważność liczy się od 31.12 tego roku.
    rok: int
    # Kwota nieodliczona, większa od zera, w pełnych groszach.
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class CzescPrawa:
    # Przychód i koszt firmy w jednym oknie udziału, w kwotach firmy, bez przeliczenia na udział.
    przychod: Decimal
    koszt: Decimal
    udzial_licznik: int
    udzial_mianownik: int


@dataclass(frozen=True, slots=True)
class PrawoRoku:
    id: int
    # False: z ksiąg nie da się ustalić dochodu z prawa, art. 30cb ust. 3.
    mozna_ustalic: bool
    # True: prawo utracone w tym roku, art. 30ca ust. 13.
    utracone: bool
    czesci: tuple[CzescPrawa, ...]
    # Koszty wskaźnika nexus z art. 30ca ust. 4, w kwotach podatnika.
    nexus_a: Decimal
    nexus_b: Decimal
    nexus_c: Decimal
    nexus_d: Decimal
    # Koszty B+R tego prawa w roku, już po udziale wspólnika.
    br_biezace: Decimal
    # Straty z tego prawa, od najstarszej.
    straty: tuple[ResztaIp, ...]
    # Reszty B+R z tego prawa, od najstarszej.
    br_reszty: tuple[ResztaIp, ...]


@dataclass(frozen=True, slots=True)
class IpBox:
    prawa: tuple[PrawoRoku, ...]
