"""Zegar silnika: jedna chwila w strefie Europe/Warsaw, niezależnie od strefy hosta.

Strefę daje baza `zoneinfo`, a nie czas systemu, bo Windows nie ma bazy stref.
Zależność `tzdata` jest po to, żeby `zoneinfo` działało tam wszędzie.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

WARSZAWA = ZoneInfo("Europe/Warsaw")


@dataclass(frozen=True, slots=True)
class Zegar:
    """Bez `staly` czyta czas systemu. Z `staly` zawsze oddaje tę samą chwilę (testy)."""

    staly: datetime | None = None

    def __post_init__(self) -> None:
        # Naiwna godzina zależy od strefy hosta, a to miałby być dowód czasu, więc odmawiamy.
        if self.staly is not None and self.staly.tzinfo is None:
            raise ValueError("Zegar przyjmuje tylko chwilę ze strefą, bo naiwna godzina zależy od hosta")

    def teraz(self) -> datetime:
        if self.staly is None:
            return datetime.now(WARSZAWA)
        return self.staly.astimezone(WARSZAWA)

    def dzis(self) -> date:
        return self.teraz().date()
