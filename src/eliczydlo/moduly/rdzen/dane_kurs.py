"""Dane kursów walut: kurs średni NBP za dzień, kursy roczne do zwolnienia SME i polecenia operacji."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from eliczydlo.silnik.okres import Okres


class ZrodloKursu(StrEnum):
    # Wartości są zapisywane w kolumnie `zrodlo` i nie zmieniają się razem z nazwami.
    NBP = "api.nbp.pl"
    RECZNY = "reczny"


class CelKursu(StrEnum):
    # Wartości są równe ograniczeniom CHECK w kolumnie `cel`.
    SME_EURO = "sme_euro"
    SME_WALUTA = "sme_waluta"


@dataclass(frozen=True, slots=True)
class KursNbp:
    # Kurs za 1 jednostkę waluty, bez zaokrąglenia. `data` to dzień publikacji tabeli.
    kurs: Decimal
    tabela: str
    data: date


@dataclass(frozen=True, slots=True)
class PobierzKurs:
    waluta: str
    # Najpóźniejszy dopuszczalny dzień tabeli. Kurs bierze się z tego dnia albo z wcześniejszego.
    dzien: date


@dataclass(frozen=True, slots=True)
class WpiszKurs:
    waluta: str
    dzien: date
    # Liczba stojąca przy kodzie waluty w tabeli A: 1, 100, 1000 albo 10000.
    jednostek: int
    kurs: Decimal
    tabela: str
    data: date


@dataclass(frozen=True, slots=True)
class CofnijKurs:
    kurs_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class ZapisanyKurs:
    id: int
    waluta: str
    dzien: date
    kurs: KursNbp
    zrodlo: ZrodloKursu


@dataclass(frozen=True, slots=True)
class PokazKursy:
    okres: Okres


@dataclass(frozen=True, slots=True)
class ListaKursow:
    wiersze: tuple[ZapisanyKurs, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class KursRoku:
    # `rok` to rok kursu, a `kurs` to ile jednostek `w_walucie` za 1 euro.
    id: int
    rok: int
    cel: CelKursu
    w_walucie: str
    data_kursu: date
    kurs: Decimal


@dataclass(frozen=True, slots=True)
class KursOss:
    # `kurs` to złote za 1 euro. `okres` to kwartał OSS albo miesiąc IOSS, a wiersz niesie tylko jego ostatni dzień.
    id: int
    okres: Okres
    data_kursu: date
    kurs: Decimal
