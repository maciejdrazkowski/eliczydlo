"""Dane zasiłku macierzyńskiego, podwyższenia i wyrównania: rodzaj urlopu, wniosek z art. 30a i części do wyrównania."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.place.dane_podstawa_zasilku import UzupelnieniePodstawy
from eliczydlo.silnik.okres import Okres


class RodzajMacierzynskiego(Enum):
    MACIERZYNSKI = auto()
    UZUPELNIAJACY = auto()
    OJCOWSKI = auto()
    RODZICIELSKI = auto()
    RODZICIELSKI_DRUGIEGO_RODZICA = auto()


@dataclass(frozen=True, slots=True)
class Wniosek30a:
    """Wniosek z art. 30a. `porod` to dzień porodu, a przy przyjęciu dziecka dzień przyjęcia, od którego liczy się termin."""

    zlozono: date
    porod: date


@dataclass(frozen=True, slots=True)
class DaneMacierzynskiego:
    rodzaj: RodzajMacierzynskiego
    okres: Okres
    podstawa: Decimal
    wniosek: Wniosek30a | None
    rodzicielski_w_pierwszym_roku: bool
    wymiar_pracy: Decimal
    zasilek_bezrobotnej: Decimal | None
    ojciec_a_matka_nieubezpieczona: bool


@dataclass(frozen=True, slots=True)
class PolecenieMacierzynskiego:
    umowa_id: int
    rodzaj: RodzajMacierzynskiego
    okres: Okres
    wniosek: Wniosek30a | None
    rodzicielski_w_pierwszym_roku: bool
    wymiar_pracy: Decimal
    zasilek_bezrobotnej: Decimal | None
    ojciec_a_matka_nieubezpieczona: bool
    podstawa: UzupelnieniePodstawy


@dataclass(frozen=True, slots=True)
class CzescMacierzynskiego:
    """Część zasiłku wypłaconego przez płatnika: okres, podstawa i kwota z podwyższeniem."""

    okres: Okres
    podstawa: Decimal
    wyplacono: Decimal


@dataclass(frozen=True, slots=True)
class DaneWyrownania:
    porod: date
    rodzicielski_w_pierwszym_roku: bool
    czesci: tuple[CzescMacierzynskiego, ...]


@dataclass(frozen=True, slots=True)
class PolecenieWyrownania:
    umowa_id: int
    porod: date
    zlozono: date
    rodzicielski_poza_firma: bool
