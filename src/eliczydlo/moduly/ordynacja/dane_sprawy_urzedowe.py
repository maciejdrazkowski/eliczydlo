"""Dane wspólnej listy spraw urzędowych: rodzaje, stany, czynności, wiersz i wynik. Żadnych reguł ani SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.odmowa import OpisOdmowy


class RodzajSprawy(Enum):
    # Kolejność członków to kolejność liczb na liście i kolejność źródeł przy równym terminie.
    PISMO = auto()
    KONTROLA = auto()
    DECYZJA = auto()
    INTERPRETACJA = auto()
    SCHEMAT = auto()
    PELNOMOCNICTWO = auto()


class StanSprawy(Enum):
    DO_UZUPELNIENIA = auto()
    PO_TERMINIE = auto()
    OTWARTA = auto()
    ZAKONCZONA = auto()


@dataclass(frozen=True, slots=True)
class PokazSprawyUrzedowe:
    """Lista nie ma pól, więc polecenie jest puste."""


@dataclass(frozen=True, slots=True)
class CzynnoscSprawy:
    # Klucz operacji, np. `ordynacja.pismo_odbierz`
    operacja: str
    nazwa: str
    # Pole polecenia, w które ekran wpisuje numer wpisu; pusty znaczy odnośnik bez numeru
    pole: str
    # Powód blokady; pusty znaczy, że czynność jest dostępna
    blokada: str


@dataclass(frozen=True, slots=True)
class SprawaUrzedowa:
    id: int
    rodzaj: RodzajSprawy
    # Numer wpisu w źródle, po którym czynność wskazuje wiersz
    wpis_id: int
    # Puste, gdy źródło nie ma organu albo znaku
    organ: str
    znak: str
    opis: str
    stan: StanSprawy
    termin: date | None
    otwarta: bool
    czynnosci: tuple[CzynnoscSprawy, ...]


@dataclass(frozen=True, slots=True)
class LiczbaRodzaju:
    rodzaj: RodzajSprawy
    otwarte: int
    wszystkie: int


@dataclass(frozen=True, slots=True)
class NieSprawdzonyRodzaj:
    id: int
    rodzaj: RodzajSprawy
    powod: OpisOdmowy


@dataclass(frozen=True, slots=True)
class WynikSprawUrzedowych:
    wiersze: tuple[SprawaUrzedowa, ...]
    # Sześć wierszy zawsze; rodzaj, który odmówił, ma zera i stoi w `niesprawdzone`
    liczby: tuple[LiczbaRodzaju, ...]
    niesprawdzone: tuple[NieSprawdzonyRodzaj, ...]
    uwagi: tuple[str, ...]
