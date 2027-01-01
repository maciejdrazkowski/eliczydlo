"""Dane oświadczenia o ryczałcie: rodzaj, pierwszy przychód, data złożenia i to, czy działalność się zaczyna.

`pierwszy_przychod` to pierwszy w roku przychód z działalności, a dla małżonków pierwszy przychód z najmu.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum


class RodzajOswiadczenia(Enum):
    RYCZALT = "ryczalt"
    REZYGNACJA = "rezygnacja"
    MALZONKOWIE = "malzonkowie"
    MALZONKOWIE_REZYGNACJA = "malzonkowie_rezygnacja"


@dataclass(frozen=True, slots=True)
class DaneOswiadczenia:
    rodzaj: RodzajOswiadczenia
    pierwszy_przychod: date
    # `None` znaczy, że daty złożenia nie wpisano. Wtedy wynik niesie sam termin, bo skutku jeszcze nie ma.
    zlozono: date | None
    # Ma znaczenie tylko dla wyboru ryczałtu: działalność rozpoczęta w roku bez oświadczenia idzie na zasady ogólne.
    rozpoczyna: bool
