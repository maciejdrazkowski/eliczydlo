"""Dane kadrowe płac: zwolnienia z art. 21 PIT, regulaminy, badania wstępne i obowiązki. Typy dla usług, reguł i operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto


class PunktArt21(Enum):
    MLODZI_148 = auto()
    POWROT_152 = auto()
    RODZINA_153 = auto()
    SENIOR_154 = auto()


@dataclass(frozen=True, slots=True)
class ZwolnienieUmowy:
    punkt: PunktArt21
    stosuj: bool
    rok_od: int | None
    rok_do: int | None
    data_oswiadczenia: date


@dataclass(frozen=True, slots=True)
class DodajZwolnienie:
    umowa_id: int
    punkt: PunktArt21
    stosuj: bool
    rok_od: int | None
    rok_do: int | None
    od: date
    do: date | None
    data_oswiadczenia: date


@dataclass(frozen=True, slots=True)
class WycofajZwolnienie:
    zwolnienie_id: int


@dataclass(frozen=True, slots=True)
class DaneRegulaminow:
    pracownicy: int
    uklad_zbiorowy: bool
    reguly_w_regulaminie_pracy: bool


@dataclass(frozen=True, slots=True)
class DaneBadan:
    dzien_dopuszczenia: date
    koniec_poprzedniej: date | None
    to_samo_stanowisko: bool
    data_orzeczenia: date | None


@dataclass(frozen=True, slots=True)
class ObowiazkiKadrowe:
    dzien: date
    uklad_zbiorowy: bool
    reguly_w_regulaminie_pracy: bool


@dataclass(frozen=True, slots=True)
class WierszObowiazku:
    obowiazek: str
    termin: date | None
    uwaga: str


@dataclass(frozen=True, slots=True)
class ListaObowiazkow:
    wiersze: tuple[WierszObowiazku, ...]
