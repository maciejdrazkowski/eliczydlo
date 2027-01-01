"""Odmowa programu: powód, którego użytkownik nie może pominąć.

Odmowa niesie kod do sprawdzenia w testach, komunikat dla człowieka i to, co zrobić dalej.
Podstawy są w polu `przepisy`, żeby odmowa mówiła, z czego wynika.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace


@dataclass(frozen=True, slots=True)
class Podstawa:
    """Miejsce w akcie prawnym, na które powołuje się wynik. Cytat jest dla człowieka, więc nie wchodzi do porównania.

    Żyje tutaj, a nie w `podstawa.py`, bo `OpisOdmowy` go niesie, a kodek musi rozwiązać jego typ bez cyklu importów.
    """

    eli: str
    jednostka: str
    cytat: str = field(default="", compare=False)


@dataclass(frozen=True, slots=True)
class OpisOdmowy:
    """Odmowa jako dane: ta sama treść może trafić do wyniku wariantu, a nie tylko do wyjątku."""

    kod: str
    komunikat: str
    co_dalej: str
    pole: str | None
    przepisy: tuple[Podstawa, ...]


# Ten sam identyfikator z innymi danymi: wspólna odmowa zapisów operacji i powtórek przełączenia
INNE_DANE = OpisOdmowy(
    kod="operacje.inne_dane",
    komunikat="Ten identyfikator był użyty z innymi danymi.",
    co_dalej="Wykonaj polecenie z nowym identyfikatorem.",
    pole=None,
    przepisy=(),
)


# Bez `frozen`: menedżer kontekstu (`contextlib`) przypisuje `__traceback__`, a zamrożona dataklasa z slotami tego
# nie przyjmuje (jej `__setattr__` woła `super()` ze starej klasy). Tożsamość zamiast równości, jak u wyjątku.
@dataclass(eq=False, slots=True)
class Odmowa(Exception):
    """Jedyny wyjątek, który dociera do użytkownika. `pole` wskazuje pole formularza, np. `pozycje.0.stawka`."""

    kod: str
    komunikat: str
    co_dalej: str
    pole: str | None = None
    przepisy: tuple[Podstawa, ...] = ()

    def __post_init__(self) -> None:
        # Bez tego `str(odmowa)` pokazałby krotkę pól zamiast komunikatu.
        # `super()` bez argumentów nie działa przed Pythonem 3.14: dataclass z `slots=True` tworzy nową klasę,
        # a `super()` wskazuje starą. Bazę wołamy wprost.
        Exception.__init__(self, self.komunikat)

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
