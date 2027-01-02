"""Dane reguł nabywcy ryczałtu: polecenia zapisu, zmiany, usunięcia i odczytu oraz wiersz reguły.

Reguła mówi, z którego źródła i punktu ryczałtu rozlicza się sprzedaż danego nabywcy, żeby wpis ewidencji
nie pytał o to za każdym razem. Kwoty reguła nie zawiera.
"""

from __future__ import annotations

from dataclasses import dataclass

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu


@dataclass(frozen=True, slots=True)
class ZapiszRegule:
    nabywca_kraj: str
    nabywca_numer: str
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    # `None` znaczy brak odpowiedzi o podmiot powiązany. Taką regułę wolno zapisać.
    powiazany: bool | None


@dataclass(frozen=True, slots=True)
class ZmienRegule:
    regula_id: int
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    powiazany: bool | None


@dataclass(frozen=True, slots=True)
class UsunRegule:
    regula_id: int


@dataclass(frozen=True, slots=True)
class PokazReguly:
    # `False` pokazuje tylko czynne reguły, `True` dokłada wycofane.
    wycofane: bool


@dataclass(frozen=True, slots=True)
class RegulaPrzychodu:
    id: int
    nabywca_kraj: str
    nabywca_numer: str
    zrodlo: ZrodloPrzychodu
    punkt: Punkt
    powiazany: bool | None
    czynna: bool


@dataclass(frozen=True, slots=True)
class ListaRegul:
    wiersze: tuple[RegulaPrzychodu, ...]
    uwagi: tuple[str, ...]
