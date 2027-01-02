"""Dane zawieszenia i niezdolności do pracy właściciela: dane reguł, poleceń i wyniku odczytu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class DaneSkutkow:
    # Skutki zawieszenia liczy się na koniec miesiąca, więc opisują cały miesiąc, a nie pojedynczy dzień.
    caly_miesiac: bool
    inni_ubezpieczeni: bool
    dobrowolne_er: bool
    chorobowe_przed: bool


@dataclass(frozen=True, slots=True)
class DaneOpieki:
    # Części rosnąco, razem z tą, którą się sprawdza. Usługa dokłada wcześniejsze części z rdzenia.
    czesci: tuple[Okres, ...]
    urodzenie_dziecka: date
    orzeczenie: bool
    dzialalnosc_od: date
    # Art. 6a ust. 2: składki płacone bez przerwy bezpośrednio przed opieką, odpowiedź użytkownika.
    skladki_nieprzerwane: bool


@dataclass(frozen=True, slots=True)
class ZapiszNiezdolnosc:
    osoba_id: int
    od: date
    do: date
    warunki_zasilku: bool


@dataclass(frozen=True, slots=True)
class CofnijNiezdolnosc:
    oswiadczenie_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class SprawdzOpieke:
    osoba_id: int
    od: date
    do: date
    urodzenie_dziecka: date
    orzeczenie: bool
    skladki_nieprzerwane: bool


@dataclass(frozen=True, slots=True)
class WynikOpieki:
    najpozniejszy_koniec: date
