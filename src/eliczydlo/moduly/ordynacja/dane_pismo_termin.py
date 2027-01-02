"""Dane zachowania terminu przy piśmie do organu: droga pisma i daty, z których wynika dzień złożenia. Żadnych reguł ani SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class DrogaPisma(Enum):
    E_DORECZENIA = auto()
    POCZTA_POLSKA = auto()
    POCZTA_UE = auto()
    POCZTA_POZA_UE = auto()
    KONSULAT = auto()
    URZAD = auto()
    # Kurier obejmuje też inną firmę pocztową w Polsce.
    KURIER = auto()


@dataclass(frozen=True, slots=True)
class DanePisma:
    droga: DrogaPisma
    # Ostatni dzień terminu, do którego pismo ma być złożone.
    termin: date
    # Dzień nadania, wysłania albo złożenia w konsulacie; None znaczy, że nie podano.
    wyslano: date | None
    # Tylko dla e-Doręczeń: czy system wydał dowód otrzymania; None znaczy, że nie wiadomo.
    dowod_otrzymania: bool | None
    # Dzień dotarcia do polskiej placówki po nadaniu spoza UE albo do urzędu i kuriera; None znaczy, że nie podano.
    dotarlo: date | None
