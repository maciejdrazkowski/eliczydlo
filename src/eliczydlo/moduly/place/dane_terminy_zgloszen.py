"""Typy terminów zgłoszeń do ZUS dla umów płacowych: zdarzenia, dokumenty, pytania i wyniki."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class ZdarzenieZgloszenia(Enum):
    # Pracownik z art. 18 ust. 12 SUS: zgłoszenie i wyrejestrowanie idą za terminem składek.
    POWSTANIE_ART_18 = auto()
    USTANIE_ART_18 = auto()
    UMOWA_O_DZIELO = auto()
    # Decyzja PIP o istnieniu stosunku pracy: przy odwołaniu do sądu liczy się prawomocność orzeczenia.
    DECYZJA_PIP = auto()


class DokumentZus(Enum):
    ZUA = auto()
    ZZA = auto()
    ZWUA = auto()
    ZWUA_I_ZUA = auto()
    RUD = auto()
    ZIUA = auto()


@dataclass(frozen=True, slots=True)
class DaneTerminuZgloszenia:
    """Dzień zdarzenia przychodzi jako `na_dzien` reguły. Termin składek czyta tylko powstanie z art. 18 ust. 12."""

    zdarzenie: ZdarzenieZgloszenia
    termin_skladek: date | None


@dataclass(frozen=True, slots=True)
class TerminUmowy:
    umowa_id: int
    dokument: DokumentZus
    zdarzenie: date
    termin: date
    # Dzień odnotowania z rdzenia, `None` znaczy, że zgłoszenia nie odnotowano.
    odnotowano: date | None
    # Ślad reguły tej paczki; `None` dla terminów liczonych przez `zus`.
    obliczenie: Obliczenie | None


@dataclass(frozen=True, slots=True)
class PytanieTerminow:
    umowa_id: int
    art_18_ust_12: bool
    termin_skladek: date | None
    zmiana_danych: date | None
    zmiana_tytulu: date | None
    decyzja_pip: date | None


@dataclass(frozen=True, slots=True)
class ListaTerminowUmowy:
    wiersze: tuple[TerminUmowy, ...]
