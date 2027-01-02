"""Dane Małego ZUS Plus: wejście reguł podstawy i limitu, miesiące historii i polecenie ustalenia podstawy za rok."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


class FormaPoprzedniegoRoku(Enum):
    SKALA = "skala"
    LINIOWY = "liniowy"
    RYCZALT = "ryczalt"
    KARTA = "karta"


@dataclass(frozen=True, slots=True)
class CzescRoku:
    # Przy karcie bez zwolnienia z VAT przychód to sprzedaż opodatkowana bez tego podatku. Dochód i składki są tylko przy skali i liniowym.
    forma: FormaPoprzedniegoRoku
    przychod: Decimal
    dochod: Decimal | None
    skladki_w_kosztach: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneMzp:
    rodzaj: RodzajTytulu
    od: Okres
    czesci: tuple[CzescRoku, ...]
    dni_dzialalnosci: int
    karta_ze_zwolnieniem_vat: bool
    preferencje_przysluguja: bool
    inna_dzialalnosc_w_poprzednim_roku: bool | None
    praca_dla_bylego_pracodawcy: bool | None


@dataclass(frozen=True, slots=True)
class MiesiacMzp:
    miesiac: Okres
    dni_dzialalnosci: int
    # 1 znaczy, że za ten miesiąc ustalono podstawę z art. 18c.
    mzp: int


@dataclass(frozen=True, slots=True)
class DaneLimituMzp:
    miesiace: tuple[MiesiacMzp, ...]
    badany: Okres


@dataclass(frozen=True, slots=True)
class UstalMzp:
    osoba_id: int
    # Pierwszy miesiąc MZP w roku, którego dotyczy podstawa.
    od: Okres
    czesci: tuple[CzescRoku, ...]
    karta_ze_zwolnieniem_vat: bool
    inna_dzialalnosc_w_poprzednim_roku: bool | None
    praca_dla_bylego_pracodawcy: bool | None
    pierwsza_dzialalnosc: bool | None
    koniec_poprzedniej: date | None


@dataclass(frozen=True, slots=True)
class WynikMzp:
    podstawa: Decimal
    obliczenie: Obliczenie
    limit: Obliczenie
    ostatni_miesiac: Okres
    do_korekty: tuple[Okres, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class InformacjaMzp:
    # Dane do informacji rocznej: części z poprzedniego roku, dochód po zsumowaniu części i podstawa za rok.
    rok: int
    czesci: tuple[CzescRoku, ...]
    przychod: Decimal
    dochod: Decimal
    dni_dzialalnosci: int
    podstawa: Decimal


@dataclass(frozen=True, slots=True)
class ZrezygnujZMzp:
    osoba_id: int
    miesiac: Okres
