"""Okna i okresy dat. Oba końce są włączone.

`Okno` mówi, kiedy coś obowiązuje. `Okres` to przedział do rozliczenia, który dzieli się
na części kalendarzowe (miesiące, lata) przycięte do jego granic.
"""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True, slots=True)
class Okno:
    """Przedział obowiązywania. `do` równe `None` znaczy, że trwa bez końca."""

    od: date
    do: date | None

    def __post_init__(self) -> None:
        if self.do is not None and self.do < self.od:
            raise ValueError(f"Okno kończy się przed początkiem: od {self.od} do {self.do}.")

    def zawiera(self, dzien: date) -> bool:
        return self.od <= dzien and (self.do is None or dzien <= self.do)


@dataclass(frozen=True, slots=True)
class Okres:
    """Przedział do rozliczenia."""

    od: date
    do: date

    def __post_init__(self) -> None:
        if self.do < self.od:
            raise ValueError(f"Okres kończy się przed początkiem: od {self.od} do {self.do}.")

    @classmethod
    def miesiac(cls, rok: int, miesiac: int) -> Okres:
        return cls(date(rok, miesiac, 1), _koniec_miesiaca(rok, miesiac))

    @classmethod
    def kwartal(cls, rok: int, kwartal: int) -> Okres:
        if kwartal not in (1, 2, 3, 4):
            raise ValueError(f"Kwartał musi być od 1 do 4, podano {kwartal}.")
        pierwszy_miesiac = 3 * (kwartal - 1) + 1
        return cls(date(rok, pierwszy_miesiac, 1), _koniec_miesiaca(rok, pierwszy_miesiac + 2))

    @classmethod
    def rok(cls, rok: int) -> Okres:
        return cls(date(rok, 1, 1), date(rok, 12, 31))

    # Rachunki miesięczne (odpisy, liczba miesięcy roku) biorą miesiące stąd, żeby każda reguła
    # dostała tę samą listę części kalendarzowych.
    def miesiace(self) -> tuple[Okres, ...]:
        miesiace: list[Okres] = []
        rok, miesiac = self.od.year, self.od.month
        while (rok, miesiac) <= (self.do.year, self.do.month):
            miesiace.append(Okres.miesiac(rok, miesiac))
            rok, miesiac = (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)
        return self._przytnij_wszystkie(miesiace)

    def lata(self) -> tuple[Okres, ...]:
        return self._przytnij_wszystkie(Okres.rok(rok) for rok in range(self.od.year, self.do.year + 1))

    def przytnij(self, okno: Okno) -> Okres | None:
        od = max(self.od, okno.od)
        do = self.do if okno.do is None else min(self.do, okno.do)
        if do < od:
            return None
        return Okres(od, do)

    def _przytnij_wszystkie(self, kalendarz: Iterable[Okres]) -> tuple[Okres, ...]:
        okno = Okno(self.od, self.do)
        czesci = (kalendarzowy.przytnij(okno) for kalendarzowy in kalendarz)
        return tuple(czesc for czesc in czesci if czesc is not None)


def dzien_po(dzien: date) -> date:
    return dzien + timedelta(days=1)


def dzien_przed(dzien: date) -> date:
    return dzien - timedelta(days=1)


def _koniec_miesiaca(rok: int, miesiac: int) -> date:
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])
