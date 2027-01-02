"""Odsetki, dług na kapitał i odpis należności CIT: dane reguł, przesłanki odpisu i polecenia usługi.

Dane reguł dostają wyłącznie reguły. Polecenia są płaskie, bo formularz nie przenosi pojedynczej zagnieżdżonej dataklasy.
Usługa składa z nich dane reguł.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.moduly.cit.dane_roznice import ZrodloPrzychodow


class CelDlugu(Enum):
    NABYCIE_SPOLKI = "nabycie_spolki"
    TRANSAKCJA_KAPITALOWA = "transakcja_kapitalowa"


class PrzeslankaNiesciagalnosci(Enum):
    DLUZNIK_ZMARL_LIKWIDACJA_UPADLOSC = "dluznik_zmarl_likwidacja_upadlosc"
    RESTRUKTURYZACJA = "restrukturyzacja"
    WYROK_I_EGZEKUCJA = "wyrok_i_egzekucja"
    SPOR_SADOWY = "spor_sadowy"
    INNA_UPRAWDOPODOBNIONA = "inna_uprawdopodobniona"
    BRAK = "brak"


@dataclass(frozen=True, slots=True)
class DaneOdsetek:
    naliczone: Decimal
    zaplacone: Decimal
    umorzone: Decimal
    od_wlasnego_kapitalu: bool


@dataclass(frozen=True, slots=True)
class DaneDluguNaKapital:
    poczatek_roku: date
    koszty: Decimal
    cel: CelDlugu
    kapital_calkowity: Decimal
    kapital_na_cel: Decimal
    od_powiazanego: bool | None
    od_banku_ue: bool
    nabycie_niepowiazanego: bool
    kontynuacja_dzialalnosci: bool | None
    kolejne_finansowanie: bool
    niesplacony_pierwotny: Decimal | None


@dataclass(frozen=True, slots=True)
class DaneOdpisuNaleznosci:
    odpis: Decimal
    naleznosc: Decimal
    w_przychodach_naleznych: Decimal
    przeslanka: PrzeslankaNiesciagalnosci
    uzasadnienie: str | None


@dataclass(frozen=True, slots=True)
class UjmijOdsetki:
    naliczone: Decimal
    zaplacone: Decimal
    umorzone: Decimal
    od_wlasnego_kapitalu: bool
    zrodlo: ZrodloPrzychodow
    dzien: date
    opis: str
    dekret_id: int | None


@dataclass(frozen=True, slots=True)
class ZaplacOdsetki:
    roznica_id: int
    dzien: date
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class UjmijDlugNaKapital:
    koszty: Decimal
    cel: CelDlugu
    kapital_calkowity: Decimal
    kapital_na_cel: Decimal
    od_powiazanego: bool | None
    od_banku_ue: bool
    nabycie_niepowiazanego: bool
    kontynuacja_dzialalnosci: bool | None
    kolejne_finansowanie: bool
    niesplacony_pierwotny: Decimal | None
    zrodlo: ZrodloPrzychodow
    dzien: date
    opis: str
    dekret_id: int | None


@dataclass(frozen=True, slots=True)
class UjmijOdpisNaleznosci:
    odpis: Decimal
    naleznosc: Decimal
    w_przychodach_naleznych: Decimal
    przeslanka: PrzeslankaNiesciagalnosci
    uzasadnienie: str | None
    zrodlo: ZrodloPrzychodow
    dzien: date
    opis: str
    dekret_id: int | None
