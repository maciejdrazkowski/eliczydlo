"""Dane interpretacji indywidualnej: wejścia reguł, polecenia operacji i wyniki. Bez reguł i SQL."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class Rozliczenie(Enum):
    ROCZNE = auto()
    KWARTALNE = auto()
    MIESIECZNE = auto()


class ZamkniecieWniosku(Enum):
    BEZ_ROZPATRZENIA = auto()
    ODMOWA_WSZCZECIA = auto()
    WYCOFANY = auto()
    PRZYJETA_MILCZACA = auto()


@dataclass(frozen=True, slots=True)
class DaneOplaty:
    zlozono: date
    stany_faktyczne: int


@dataclass(frozen=True, slots=True)
class DaneMilczacej:
    otrzymano: date
    dni_wylaczone: int
    # None znaczy, że nie wydano albo nie znamy dnia wydania.
    wydano: date | None


@dataclass(frozen=True, slots=True)
class DaneOchrony:
    doreczono_zmiane: date
    rozliczenie: Rozliczenie
    koniec_roku_podatkowego: date


@dataclass(frozen=True, slots=True)
class DodajInterpretacje:
    znak: str
    zakres: str
    zlozono: date
    # None znaczy, że organ otrzymał wniosek w dniu złożenia.
    otrzymano: date | None
    stany_faktyczne: int
    dni_wylaczone: int


@dataclass(frozen=True, slots=True)
class UzupelnijInterpretacje:
    id: int
    dni_wylaczone: int
    otrzymano: date | None
    wydano: date | None
    doreczono: date | None
    zmieniono: date | None
    rozliczenie: Rozliczenie | None


@dataclass(frozen=True, slots=True)
class ZamknijInterpretacje:
    id: int
    zamkniecie: ZamkniecieWniosku
    dzien: date


@dataclass(frozen=True, slots=True)
class WycofajInterpretacje:
    id: int
    powod: str


@dataclass(frozen=True, slots=True)
class StanInterpretacji:
    id: int
    znak: str
    zakres: str
    oplata: Decimal | None
    oplata_do: date | None
    wydac_do: date | None
    milczaca_od: date | None
    chroni_do: date | None
    opis: str


@dataclass(frozen=True, slots=True)
class InterpretacjaNaLiscie:
    id: int
    znak: str
    zakres: str
    wydac_do: date | None
    wydano: date | None
    otwarta: bool


@dataclass(frozen=True, slots=True)
class PokazInterpretacje:
    """Polecenie odczytu listy bez parametrów."""


@dataclass(frozen=True, slots=True)
class ListaInterpretacji:
    wiersze: tuple[StanInterpretacji, ...]
    uwagi: tuple[str, ...]
