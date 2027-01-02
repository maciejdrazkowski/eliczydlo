"""Dane sprzedaży wysyłkowej do UE (art. 22a, 130a-130d, 138a-138h ustawy o VAT): miejsce WSTO, OSS, IOSS i ich zapisy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.vat.dane_sme import Procedura
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class DaneWsto:
    # Kwoty bez VAT w złotych. `poprzedni_rok` to WSTO i usługi z art. 28k ust. 1 dla konsumentów z UE.
    poprzedni_rok: Decimal
    biezacy_przed: Decimal
    ta_dostawa: Decimal
    siedziba_tylko_pl: bool
    stale_miejsce_ue: bool
    wysylka_z_pl: bool
    # Dzień wyboru z art. 22a ust. 3; `None` znaczy, że nie wybrano.
    wybor_konsumpcji: date | None
    # Czynne okno OSS na dzień dostawy, bo OSS od 2027 r. liczy się jak wybór (art. 22a ust. 3a).
    oss: bool


@dataclass(frozen=True, slots=True)
class DaneIoss:
    # Wartość przesyłki w euro.
    wartosc_przesylki: Decimal
    z_panstwa_trzeciego: bool


@dataclass(frozen=True, slots=True)
class ZacznijProcedure:
    procedura: Procedura
    numer: str
    od: date
    posrednik: str | None
    panstwo: str


@dataclass(frozen=True, slots=True)
class ZakonczProcedure:
    procedura: Procedura
    ostatni_dzien: date


@dataclass(frozen=True, slots=True)
class PoprawDateProcedury:
    procedura_id: int
    od: date
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladProcedury:
    procedura: Procedura
    numer: str
    od: date
    do: date | None
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ZapiszIoss:
    okres: Okres
    kraj: str
    stawka: Decimal
    waluta: str
    podstawa: Decimal
    podatek: Decimal


@dataclass(frozen=True, slots=True)
class StornujIoss:
    wpis_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZlozProcedure:
    procedura: Procedura
    okres: Okres
    dzien: date
    identyfikator: str


@dataclass(frozen=True, slots=True)
class CofnijZlozenieProcedury:
    zlozenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PodgladZlozenia:
    zlozenie_id: int
    rodzaj: str
    okres: str
    skutki: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SprawdzWsto:
    poprzedni_rok: Decimal
    biezacy_przed: Decimal
    ta_dostawa: Decimal
    siedziba_tylko_pl: bool
    stale_miejsce_ue: bool
    wysylka_z_pl: bool
    wybor_konsumpcji: date | None
    dzien: date


@dataclass(frozen=True, slots=True)
class PokazProcedury:
    rok: int


@dataclass(frozen=True, slots=True)
class WierszProcedury:
    # `id` jest numerem okna albo pozycji IOSS, a `rodzaj` mówi, którego z nich.
    id: int
    rodzaj: str
    procedura: str
    opis: str


@dataclass(frozen=True, slots=True)
class ListaProcedur:
    wiersze: tuple[WierszProcedury, ...]
    uwagi: tuple[str, ...]
