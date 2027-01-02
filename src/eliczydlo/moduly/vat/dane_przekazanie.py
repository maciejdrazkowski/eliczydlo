"""Dane nieodpłatnych przekazań VAT (art. 7 i 8 ustawy o VAT): rodzaje, polecenia, wyniki i podglądy. Bez SQL i bez reguł."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto

from eliczydlo.silnik.slad import Obliczenie


class RodzajPrzekazania(Enum):
    TOWAR_CELE_OSOBISTE = auto()
    TOWAR_DAROWIZNA = auto()
    PREZENT = auto()
    PROBKA = auto()
    UZYCIE_TOWARU = auto()
    USLUGA_CELE_OSOBISTE = auto()
    USLUGA_INNA = auto()


class WyborStawki(Enum):
    PODSTAWOWA = auto()
    OBNIZONA = auto()
    OBNIZONA_DRUGA = auto()


@dataclass(frozen=True, slots=True)
class DanePrzekazania:
    # Dane, które czyta reguła. Kwoty są bez podatku, a suma roku osoby liczy się z tym prezentem.
    rodzaj: RodzajPrzekazania
    # Przekazanie na cele związane z działalnością.
    cel_firmowy: bool
    # None: nie wiadomo, czy przy zakupie przysługiwało odliczenie.
    prawo_do_odliczenia: bool | None
    podstawa: Decimal
    stawka: WyborStawki
    # Prezent wpisany do ewidencji osób.
    w_ewidencji_osob: bool
    suma_roku_osoby: Decimal | None
    cena_jednostkowa: Decimal | None
    # art. 7 ust. 7: None, gdy użytkownik jeszcze nie odpowiedział.
    probka_spelnia_warunki: bool | None
    # Pojazd z odliczeniem według art. 86a ust. 1, którego użycie nie jest opodatkowane.
    pojazd_50: bool


@dataclass(frozen=True, slots=True)
class ZapiszPrzekazanie:
    rodzaj: RodzajPrzekazania
    dzien: date
    opis: str
    osoba: str | None
    wartosc: Decimal
    cena_jednostkowa: Decimal | None
    cel_firmowy: bool
    prawo_do_odliczenia: bool | None
    probka_spelnia_warunki: bool | None
    pojazd_50: bool
    stawka: WyborStawki


@dataclass(frozen=True, slots=True)
class CofnijPrzekazanie:
    # Dokładnie jedno z dwóch pól: prezent z ewidencji osób albo wpis VAT spoza ewidencji.
    prezent_id: int | None
    wpis_id: int | None
    powod: str


@dataclass(frozen=True, slots=True)
class Prezent:
    # Czynny zapis ewidencji osób. Cofnięty prezent nie wraca do tej postaci.
    id: int
    osoba: str
    dzien: date
    wartosc: Decimal
    stawka: WyborStawki
    prawo_do_odliczenia: bool
    vat_wpis_id: int | None


@dataclass(frozen=True, slots=True)
class WynikPrzekazania:
    prezent_id: int | None
    wpis_id: int | None
    obliczenie: Obliczenie
    # Wcześniejsze prezenty tej osoby, które tym zapisem dostały wpis VAT.
    do_poprawy: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class WynikCofniecia:
    # Pozostałe prezenty, które po cofnięciu odzyskały zwolnienie.
    zdjeto_vat: tuple[int, ...]
    uwagi: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PodgladPrzekazania:
    podstawa: Decimal
    podatek: Decimal
    wpisy: str
    uwagi: str


@dataclass(frozen=True, slots=True)
class PodgladCofniecia:
    skutki: str
    uwagi: str


@dataclass(frozen=True, slots=True)
class PolecenieRoku:
    rok: int


@dataclass(frozen=True, slots=True)
class SumaOsoby:
    osoba: str
    suma_roku: Decimal
    liczba: int


@dataclass(frozen=True, slots=True)
class ListaSumOsob:
    # Wynik listy operacji: strona czyta pole `wiersze`, a kolumny nazywają pola wiersza.
    wiersze: tuple[SumaOsoby, ...]
