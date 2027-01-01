"""Dane ulgi na dzieci: dzieci z miesiącami prawa, stan rodziny i kwoty podatnika, które czyta reguła."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class StanRodziny(Enum):
    MALZENSTWO_CALY_ROK = auto()
    SAMOTNY_RODZIC = auto()
    INNY = auto()
    # Nie wiadomo, czy podatnik wychowuje dziecko sam, więc próg dochodu sprawdza się dla obu możliwości.
    SAMOTNOSC_NIEUSTALONA = auto()


@dataclass(frozen=True, slots=True)
class DniMiesiaca:
    # Miesiąc, w którym pieczę dzieli się z drugim rodzicem (art. 27f ust. 3). Dni od 1 do 30.
    miesiac: int
    dni: int


@dataclass(frozen=True, slots=True)
class DzieckoUlgi:
    data_urodzenia: date
    # Numery pełnych miesięcy prawa, od 1 do 12, bez powtórzeń.
    miesiace: tuple[int, ...]
    # Miesiące dzielone z drugim rodzicem. Jeden miesiąc nie wchodzi jednocześnie do `miesiace`.
    dni: tuple[DniMiesiaca, ...]
    # Część ulgi odliczana przez pytającego, ustalona z drugim rodzicem (art. 27f ust. 4). Od 0 do 1.
    udzial: Decimal
    # Orzeczenie albo decyzja z art. 26 ust. 7d znosi próg dochodu (art. 27f ust. 2e). None znaczy, że nie wiadomo.
    orzeczenie: bool | None


@dataclass(frozen=True, slots=True)
class DaneUlgiNaDzieci:
    dzieci: tuple[DzieckoUlgi, ...]
    # Potrzebny tylko wtedy, gdy próg dochodu może odebrać ulgę.
    stan: StanRodziny | None
    # Dochód z art. 27, 30b i 30c po składkach (art. 27f ust. 2a).
    dochod: Decimal
    dochod_malzonka: Decimal | None
    # Podatek z art. 27 po wcześniejszych odliczeniach.
    podatek: Decimal
    # Składki z art. 27f ust. 9. Przy małżeństwie to suma składek obojga (ust. 10 i 11).
    skladki: Decimal
