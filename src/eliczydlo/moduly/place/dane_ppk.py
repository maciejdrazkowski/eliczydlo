"""Dane PPK: zdarzenia umowy o prowadzenie, wejścia reguł i polecenia. Bez reguł, SQL i sieci."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from eliczydlo.silnik.slad import Obliczenie


class RodzajZdarzeniaPpk(Enum):
    # Wartość to zapis w kolumnie `rodzaj`, żeby baza i kod mówiły tym samym słowem.
    UMOWA_O_PROWADZENIE = "umowa_o_prowadzenie"
    REZYGNACJA = "rezygnacja"
    WNIOSEK = "wniosek"
    WYSOKOSC = "wysokosc"


@dataclass(frozen=True, slots=True)
class DaneUmowyPpk:
    # Początek liczenia to początek umowy cofnięty o dni zatrudnienia w firmie z poprzednich 12 miesięcy (art. 16 ust. 2).
    poczatek_liczenia: date
    dzien_zatrudnienia: date
    data_urodzenia: date
    # Osoba zatrudniona w rozumieniu art. 2 ust. 1 pkt 18, liczy usługa z rodzaju umowy i składek.
    osoba_zatrudniona: bool
    # Zdarzenia wniosek i rezygnacja dotyczą dnia sprawdzenia.
    wniosek: bool
    rezygnacja: bool
    # Polecenie: firma jest mikroprzedsiębiorcą i każda osoba zatrudniona złożyła rezygnację.
    mikro_wszyscy_zrezygnowali: bool


@dataclass(frozen=True, slots=True)
class DaneStanuPpk:
    data_urodzenia: date
    # Dzień umowy o prowadzenie PPK, rezygnacji i wniosku, liczony przez usługę z czynnych zdarzeń.
    umowa_od: date | None
    rezygnacja: date | None
    wniosek: date | None
    # Ostatni 1 kwietnia cyklu nie późniejszy niż dzień wypłaty.
    poczatek_cyklu: date


@dataclass(frozen=True, slots=True)
class DaneWplatPpk:
    # Wynagrodzenie to podstawa składek wypłaty; wynagrodzenie wcześniejsze to wypłaty tego samego miesiąca przed nią.
    wynagrodzenie: Decimal
    wynagrodzenie_wczesniejsze: Decimal
    # Ułamki z ostatniego zdarzenia wysokości; bez zdarzenia usługa podaje 0.02, 0 i 0.
    podstawowa: Decimal
    dodatkowa_uczestnika: Decimal
    dodatkowa_pracodawcy: Decimal


@dataclass(frozen=True, slots=True)
class DodajZdarzeniePpk:
    umowa_id: int
    rodzaj: RodzajZdarzeniaPpk
    dzien: date
    # Ułamki tylko przy wysokości; przy innych zdarzeniach są puste.
    podstawowa: Decimal | None
    dodatkowa_uczestnika: Decimal | None
    dodatkowa_pracodawcy: Decimal | None


@dataclass(frozen=True, slots=True)
class CofnijZdarzeniePpk:
    zdarzenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class PokazPpk:
    umowa_id: int
    wyplata: date


@dataclass(frozen=True, slots=True)
class ZapisanoZdarzenie:
    zdarzenie_id: int


@dataclass(frozen=True, slots=True)
class StanPpk:
    obliczenie: Obliczenie
    # Uwagi to zdania dla człowieka, np. zwrot wpłat z miesiąca rezygnacji; wynik reguły zostaje bez zmian.
    uwagi: tuple[str, ...]
