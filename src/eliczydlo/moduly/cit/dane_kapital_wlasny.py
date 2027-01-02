"""Koszt dopłat i zatrzymanego zysku CIT: rodzaje wkładów, dane reguł, polecenia usługi i jej wyniki.

Dane reguł dostają wyłącznie reguły. Polecenia są płaskie, jak w `dane_finansowanie_nkup`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum


class RodzajKapitalu(Enum):
    DOPLATA = "doplata"
    ZYSK_ZATRZYMANY = "zysk_zatrzymany"


@dataclass(frozen=True, slots=True)
class WkladKapitalu:
    id: int
    rodzaj: RodzajKapitalu
    # Kwota w złotych z groszami, dodatnia.
    kwota: Decimal
    # Granice roku podatkowego, w którym wkład wpłynął na rachunek spółki.
    rok_od: date
    rok_do: date
    na_pokrycie_straty: bool
    bez_uzasadnienia: bool

    def objety_kosztem(self) -> bool:
        # Wkład na pokrycie straty bilansowej i bez uzasadnienia ekonomicznego nie daje kosztu.
        return not self.na_pokrycie_straty and not self.bez_uzasadnienia


@dataclass(frozen=True, slots=True)
class DaneKosztuKapitalu:
    # Numer roku przy każdym wkładzie, w tej samej kolejności: 1 w roku wpływu, 2 i 3 w kolejnych, 4 gdy później,
    # 0 gdy wcześniej.
    numer_roku: tuple[int, ...]
    wklady: tuple[WkladKapitalu, ...]
    # Ułamek, np. 0,04 dla 4 %.
    stopa_referencyjna: Decimal


@dataclass(frozen=True, slots=True)
class DaneZwrotuDoplaty:
    rodzaj: RodzajKapitalu
    kwota: Decimal
    zwrocono: Decimal
    # Koszty odliczone od wniesionej kwoty, już przypadające na ten wkład.
    odliczone_koszty: Decimal
    koniec_roku_wniesienia: date
    dzien_zwrotu: date


@dataclass(frozen=True, slots=True)
class DodajWklad:
    rodzaj: RodzajKapitalu
    kwota: Decimal
    data_wplywu: date
    na_pokrycie_straty: bool
    bez_uzasadnienia: bool
    dekret_id: int | None = None


@dataclass(frozen=True, slots=True)
class CofnijWklad:
    wklad_id: int
    powod: str


@dataclass(frozen=True, slots=True)
class UjmijKosztKapitalu:
    # Ostatni dzień roku podatkowego, za który ujmuje się koszt.
    rok_koniec: date
    stopa_referencyjna: Decimal | None


@dataclass(frozen=True, slots=True)
class ZwrocDoplate:
    wklad_id: int
    dzien_zwrotu: date
    zwrocono: Decimal
    przejecie: bool


@dataclass(frozen=True, slots=True)
class ZapisanyWklad:
    id: int
    rodzaj: RodzajKapitalu
    kwota: Decimal


@dataclass(frozen=True, slots=True)
class CofnietyWklad:
    id: int
    wklad_id: int


@dataclass(frozen=True, slots=True)
class KosztKapitalu:
    # Numer ujęcia roku, albo None, gdy koszt wyszedł zero i nic nie zapisano.
    id: int | None
    rok_koniec: date
    kwota: Decimal
    # Prawda, gdy ponowne ujęcie odwróciło poprzednie ujęcie tego roku.
    zastapiono: bool


@dataclass(frozen=True, slots=True)
class WynikZwrotu:
    id: int
    przychod: Decimal
    niejasne: bool
