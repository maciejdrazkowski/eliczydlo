"""Dane zasiłku opiekuńczego: rodzaj opieki, dni już wykorzystane w roku i polecenie usługi."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane_nieobecnosci import RodzajOpieki
from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class WykorzystaneDni:
    """Dni zasiłku opiekuńczego w roku kalendarzowym, osobno dla grup z art. 33 ust. 1 i 2."""

    dzieci: int
    niepelnosprawne: int
    inni: int


@dataclass(frozen=True, slots=True)
class DaneOpieki:
    """Jeden miesiąc opieki. `urodzenie_dziecka` jest `None` dla innego członka rodziny."""

    rodzaj: RodzajOpieki
    okres: Okres
    podstawa: Decimal
    urodzenie_dziecka: date | None
    inni_moga_zapewnic_opieke: bool
    wykorzystane: WykorzystaneDni


@dataclass(frozen=True, slots=True)
class PolecenieOpieki:
    """Polecenie z formularza. `dni_u_innych` to dni w roku początku okresu u innych płatników."""

    umowa_id: int
    rodzaj: RodzajOpieki
    okres: Okres
    urodzenie_dziecka: date | None
    inni_moga_zapewnic_opieke: bool
    dni_u_innych: WykorzystaneDni
    podstawa: UzupelnieniePodstawy
