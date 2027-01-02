"""Dane prawa do korekty przy postępowaniach z art. 81b: dzień, postępowania i dni wcześniejszych korekt. Żadnych reguł ani SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.moduly.ordynacja.dane_postepowania import Postepowanie


class PrzyczynaKorekty(Enum):
    # Brak przyczyny znaczy, że korektę wolno złożyć.
    BRAK = auto()
    TRWA = auto()
    DECYZJA = auto()
    PO_TERMINIE_119G = auto()


@dataclass(frozen=True, slots=True)
class DaneKorekty81b:
    # Dzień, na który sprawdzamy prawo do korekty.
    dzien: date
    # Postępowania o tym podatku i przecinającym się okresie; te, które wszczęto po dniu, reguła pomija.
    postepowania: tuple[Postepowanie, ...]
    # Dni złożenia wcześniejszych korekt tego okresu; podaje moduł podatku.
    korekty_zlozone: tuple[date, ...]
