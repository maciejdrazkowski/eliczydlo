"""Dane ustaleń podatnika ryczałtu: rozliczenie najmu, punkt 4 spoza firmy, sposób wpłat i wiersze listy.

Wartości enumów są zapisane w bazie jako oświadczenia i kwoty rdzenia, więc nie mogą się zmienić.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.silnik.okres import Okres


class RozliczenieNajmu(Enum):
    TYLKO_PODATNIK = "tylko_podatnik"
    WEDLUG_UDZIALU = "wedlug_udzialu"
    CALOSC_PODATNIK = "calosc_podatnik"
    CALOSC_MALZONEK = "calosc_malzonek"


class KolejnoscDnia(Enum):
    # Kolejność wpisów tego samego dnia decyduje, czy kwota wchodzi do limitu przed wpisami firmy czy po nich.
    PRZED = "przed"
    PO = "po"


class SposobWplat(Enum):
    MIESIECZNE = "miesieczne"
    KWARTALNE = "kwartalne"


class TabelaUstalen(Enum):
    # Nazwa pola mówi, z której tabeli rdzenia pochodzi wiersz, bo cofnięcie wybiera funkcję po tabeli.
    OSWIADCZENIE = auto()
    KWOTA = auto()


@dataclass(frozen=True, slots=True)
class ZapiszRozliczenieNajmu:
    od: date
    # `None` znaczy koniec roku z pola `od`.
    do: date | None
    sposob: RozliczenieNajmu
    udzial_licznik: int | None
    udzial_mianownik: int | None
    data_oswiadczenia: date | None


@dataclass(frozen=True, slots=True)
class UstalenieNajmu:
    okres: Okres
    sposob: RozliczenieNajmu
    udzial_licznik: int | None
    udzial_mianownik: int | None
    data_oswiadczenia: date | None


@dataclass(frozen=True, slots=True)
class ZapiszPunkt4Poza:
    zrodlo: ZrodloPrzychodu
    wspolnik_id: str | None
    dzien: date
    numer: str
    kwota: Decimal
    kolejnosc: KolejnoscDnia


@dataclass(frozen=True, slots=True)
class PotwierdzPunkt4Poza:
    zrodlo: ZrodloPrzychodu
    wspolnik_id: str | None
    rok: int
    do: date
    ma_przychody: bool


@dataclass(frozen=True, slots=True)
class ZapiszSposobWplat:
    rok: int
    wspolnik_id: str | None
    sposob: SposobWplat


@dataclass(frozen=True, slots=True)
class CofnijUstalenie:
    tabela: TabelaUstalen
    wiersz_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazUstalenia:
    rok: int
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class WynikUstalenia:
    id: int
    zdanie: str


@dataclass(frozen=True, slots=True)
class UstalenieWiersz:
    id: int
    tabela: TabelaUstalen
    rodzaj: str
    od: date
    do: date | None
    tresc: str
    kwota: Decimal | None


@dataclass(frozen=True, slots=True)
class ListaUstalen:
    wiersze: tuple[UstalenieWiersz, ...]
    uwagi: tuple[str, ...]
