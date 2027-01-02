"""Dane zmniejszeń przychodu ryczałtu w okresie rozliczeniowym: wiersz czynny, część po zmniejszeniach i reszta.

Kwoty są w złotych w `Decimal`. Wiersz czynny ma znak z bazy: przychód jest dodatni, zmniejszenie ujemne.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu


@dataclass(frozen=True, slots=True)
class WpisCzynny:
    id: int
    data_uzyskania: date
    numer_dowodu: str
    rodzaj: RodzajWpisu
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    kwota: Decimal
    # `None` znaczy brak odpowiedzi, tak jak w ewidencji.
    powiazany: bool | None
    dotyczy_id: int | None
    punkt_reszty: Punkt | None
    # Stawka ze starego programu; `None` znaczy wpis wprowadzony w tym programie.
    stawka_przeniesiona: Decimal | None


@dataclass(frozen=True, slots=True)
class WpisPoZmniejszeniach:
    wpis: WpisCzynny
    # Część wpisu, która została po zmniejszeniach. Zawsze większa od zera, bo wpis obniżony do zera odpada.
    przychod: Decimal


@dataclass(frozen=True, slots=True)
class ResztaZmniejszenia:
    punkt: Punkt
    zrodlo: ZrodloPrzychodu
    rodzaj: RodzajWpisu
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class PoZmniejszeniach:
    wpisy: tuple[WpisPoZmniejszeniach, ...]
    reszty: tuple[ResztaZmniejszenia, ...]
    uwagi: tuple[str, ...]
