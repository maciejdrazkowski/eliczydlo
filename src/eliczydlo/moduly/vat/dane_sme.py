"""Dane procedury SME (art. 113b ustawy o VAT): obroty w UE, kursy EBC, informacje kwartalne i okna numeru EX.

Dataclassy są `frozen=True, slots=True`, a kwoty są w `Decimal`. Wartości enumów są zapisywane w bazie albo w kodach wpisów.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class Procedura(Enum):
    # Wartości są zapisywane w kolumnie `procedura`. Procedury OSS i IOSS używają tych samych okien.
    SME = "sme"
    OSS = "oss"
    IOSS = "ioss"


class RodzajObrotu(Enum):
    W_UE = auto()
    SRODEK_TRWALY = auto()
    PRZEMIESZCZENIE_DO_UE = auto()
    POZA_UE = auto()


@dataclass(frozen=True, slots=True)
class Obrot:
    # `waluta` to kod waluty czynności, a `wartosc` jest w tej walucie, bez podatku.
    id: str
    dzien: date
    rodzaj: RodzajObrotu
    waluta: str
    wartosc: Decimal


@dataclass(frozen=True, slots=True)
class KursEbc:
    # `kurs` to jednostek waluty za 1 euro. Dla PLN to złote za euro.
    rok: int
    waluta: str
    kurs: Decimal


@dataclass(frozen=True, slots=True)
class DaneSme:
    poprzedni_rok: tuple[Obrot, ...]
    obroty: tuple[Obrot, ...]
    kursy: tuple[KursEbc, ...]
    numer_ex: str | None
    zarejestrowany: bool


@dataclass(frozen=True, slots=True)
class DaneInformacji:
    koniec_kwartalu: date


@dataclass(frozen=True, slots=True)
class PokazSme:
    rok: int


@dataclass(frozen=True, slots=True)
class InformacjaSme:
    kwartal: Okres
    obliczenie: Obliczenie
    zlozono: date | None


@dataclass(frozen=True, slots=True)
class StanSme:
    obrot: Obliczenie
    informacje: tuple[InformacjaSme, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PanstwoSme:
    kod: str
    od: date


@dataclass(frozen=True, slots=True)
class ZapiszSme:
    numer: str
    powiadomienie: date
    od: date
    panstwa: tuple[PanstwoSme, ...]


@dataclass(frozen=True, slots=True)
class ZakonczSme:
    ostatni_dzien: date


@dataclass(frozen=True, slots=True)
class OdnotujInformacje:
    rok: int
    kwartal: int
    dzien: date


@dataclass(frozen=True, slots=True)
class ZapiszKursSme:
    rok: int
    waluta: str
    data_kursu: date
    kurs: Decimal


@dataclass(frozen=True, slots=True)
class CofnijKursSme:
    kurs_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapiszObrotSme:
    dzien: date
    panstwo: str
    rodzaj: RodzajObrotu
    waluta: str
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class ZapisanyKurs:
    id: int
    rok: int
    waluta: str
