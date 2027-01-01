"""Odmowa programu: powód, którego użytkownik nie może pominąć.

Odmowa niesie kod do sprawdzenia w testach, komunikat dla człowieka i to, co zrobić dalej.
Podstawy są w polu `przepisy`, żeby odmowa mówiła, z czego wynika.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from eliczydlo.silnik.podstawa import Podstawa


@dataclass(frozen=True, slots=True)
class OpisOdmowy:
    """Odmowa jako dane: ta sama treść może trafić do wyniku wariantu, a nie tylko do wyjątku."""

    kod: str
    komunikat: str
    co_dalej: str
    pole: str | None
    przepisy: tuple[Podstawa, ...]


@dataclass(frozen=True, slots=True)
class Odmowa(Exception):
    """Jedyny wyjątek, który dociera do użytkownika. `pole` wskazuje pole formularza, np. `pozycje.0.stawka`."""

    kod: str
    komunikat: str
    co_dalej: str
    pole: str | None = None
    przepisy: tuple[Podstawa, ...] = ()

    def __post_init__(self) -> None:
        # Bez tego `str(odmowa)` pokazałby krotkę pól zamiast komunikatu.
        super().__init__(self.komunikat)

    def z_polem(self, pole: str) -> Odmowa:
        # Reguła nie importuje dataclasses, więc zmianę pola formularza robi silnik.
        return replace(self, pole=pole)

    def opis(self) -> OpisOdmowy:
        return OpisOdmowy(
            kod=self.kod,
            komunikat=self.komunikat,
            co_dalej=self.co_dalej,
            pole=self.pole,
            przepisy=self.przepisy,
        )
