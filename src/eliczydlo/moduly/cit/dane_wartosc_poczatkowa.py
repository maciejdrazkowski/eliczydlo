"""Dane kwalifikacji i wartości początkowej środka trwałego CIT, art. 16a do 16g, oraz ulepszenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


@dataclass(frozen=True, slots=True)
class DaneKwalifikacjiCit:
    grunt_lub_mieszkanie_lub_sztuka: bool
    # Pole jest pomijane: wartość początkową liczy `wartosc_i_kwalifikacja` z `DaneWartosciCit`.
    wartosc_poczatkowa: Decimal
    okres_uzywania_miesiecy: int
    bez_wzgledu_na_okres: bool
    nabyte_od_innego: bool | None
    data_przyjecia: date
    data_wprowadzenia: date | None
    koszt_od_razu: bool | None


class SposobNabyciaCit(Enum):
    KUPNO = auto()
    CZESCIOWO_ODPLATNIE = auto()
    WYTWORZENIE = auto()
    SPADEK_DAROWIZNA = auto()
    WKLAD = auto()
    LIKWIDACJA = auto()
    KONTYNUACJA = auto()


@dataclass(frozen=True, slots=True)
class DaneWartosciCit:
    sposob: SposobNabyciaCit
    # Kwota należna zbywcy bez VAT, art. 16g ust. 3.
    cena_nabycia: Decimal
    vat_nieodliczony: Decimal
    koszty_zakupu: Decimal
    # Ze znakiem, naliczone do dnia przekazania do używania, art. 16g ust. 5.
    roznice_kursowe: Decimal
    # Używane tylko przy spadku, darowiźnie, wkładzie i likwidacji, art. 16g ust. 6.
    montaz: Decimal
    koszt_wytworzenia: Decimal | None
    wartosc_rynkowa: Decimal | None
    wartosc_z_umowy: Decimal | None
    wartosc_ustalona: Decimal | None
    przychod_czesciowy: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneUlepszeniaCit:
    prace: Decimal
    prace_wczesniej_w_roku: Decimal
    wzrost_wartosci_uzytkowej: bool | None
    # Cena jednostkowa każdej części składowej lub peryferyjnej.
    czesci: tuple[Decimal, ...]


@dataclass(frozen=True, slots=True)
class DanePrzyjeciaCit:
    wartosc: DaneWartosciCit
    kwalifikacja: DaneKwalifikacjiCit
