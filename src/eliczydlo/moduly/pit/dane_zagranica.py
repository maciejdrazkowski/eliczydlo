"""Dane podatku od dochodów z zagranicy: podstawa, dochód łączny i kwoty podatku zapłaconego w każdym kraju."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class PodatekZagraniczny:
    # Jeden wpis na kraj. Odliczenie liczy się osobno dla każdego kraju, więc kraj musi mieć własne kwoty.
    kraj: str
    # Dochód uzyskany w tym kraju, w złotych, nie mniej niż zero.
    dochod: Decimal
    # Podatek zapłacony w tym kraju, w złotych, nie mniej niż zero.
    podatek: Decimal


@dataclass(frozen=True, slots=True)
class DanePodatkuZagranicy:
    # Podstawa po odliczeniach, przed zaokrągleniem. Przy wspólnym rozliczeniu obu małżonków liczy się ją łącznie.
    podstawa: Decimal
    # Wspólnie z małżonkiem albo samotny rodzic. Wtedy podstawa i dochody dzielą się na pół.
    na_polowe: bool
    # Suma dochodów przed odliczeniami, z dochodami z krajów. Od niej zależy udział każdego kraju w podatku.
    dochod_laczny: Decimal
    # Dochód zwolniony z art. 27 ust. 8. Dotyczy tylko skali, na podatku liniowym usługa podaje zero.
    dochod_zwolniony: Decimal
    # Kraje, po jednym wpisie na kraj.
    kraje: tuple[PodatekZagraniczny, ...]
