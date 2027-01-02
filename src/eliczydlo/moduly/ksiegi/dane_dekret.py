"""Dane dekretu: strony i rodzaje dowodów, kursy, polecenie zapisu i dane, z którymi reguła je sprawdza."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.okres import Okres


class Strona(Enum):
    WN = auto()
    MA = auto()


class RodzajDowodu(Enum):
    ZEWNETRZNY_OBCY = auto()
    ZEWNETRZNY_WLASNY = auto()
    WEWNETRZNY = auto()
    ZBIORCZY = auto()
    KORYGUJACY = auto()
    ZASTEPCZY = auto()
    ROZLICZENIOWY = auto()


class ZrodloKursu(Enum):
    DOWOD = auto()
    NBP = auto()
    BANK = auto()


class ZrodloDekretu(Enum):
    RECZNY = auto()
    MODUL = auto()
    BILANS_OTWARCIA = auto()
    PRZENIESIENIE_WYNIKU = auto()
    ROZLICZENIE_W_CZASIE = auto()


@dataclass(frozen=True, slots=True)
class PozycjaDekretu:
    konto: str
    strona: Strona
    kwota: Decimal
    opis: str | None = None
    waluta: str | None = None
    kwota_waluty: Decimal | None = None


@dataclass(frozen=True, slots=True)
class KursDekretu:
    """Kurs to złote za jedną jednostkę waluty, z dniem i źródłem, skąd go wzięto."""

    waluta: str
    kurs: Decimal
    dzien: date
    tabela: str | None
    zrodlo: ZrodloKursu


@dataclass(frozen=True, slots=True)
class ZapiszDekret:
    data_operacji: date
    data_ujecia: date
    rodzaj_dowodu: RodzajDowodu
    numer_dowodu: str
    data_dowodu: date | None
    opis: str
    osoba_odpowiedzialna: str
    pozycje: tuple[PozycjaDekretu, ...]
    kurs: KursDekretu | None = None
    dowody_zrodlowe: tuple[str, ...] = ()
    uzasadnienie_braku: str | None = None
    zakup_vat_lub_metale: bool | None = None
    dokument_id: int | None = None
    koryguje_id: int | None = None
    powod_korekty: str | None = None


@dataclass(frozen=True, slots=True)
class DaneDekretu:
    """Polecenie razem z tym, co usługa wie o roku, księgowaniu i kontach, zanim uruchomi regułę."""

    polecenie: ZapiszDekret
    okres: Okres
    rok_operacji_otwarty: bool
    data_zaksiegowania: date
    konta_w_dniu: tuple[str, ...]
    tolerancja: Decimal
