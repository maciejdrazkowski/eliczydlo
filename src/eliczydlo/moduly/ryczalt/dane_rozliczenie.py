"""Części przychodu ryczałtu: typ części i złożenie części z przychodów podatnika.

Kod części to źródło i stawka razy 1000, np. `D_170` to działalność ze stawką 17 %, a `N_85` najem prywatny ze stawką 8,5 %.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, assert_never

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu

_PROMIL = Decimal(1000)


@dataclass(frozen=True, slots=True)
class CzescRyczaltu:
    kod: str
    zrodlo: ZrodloPrzychodu
    stawka: Decimal
    # Złote, już po udziale wspólnika. Może mieć ułamek grosza, zaokrągla dopiero podatek.
    przychod: Decimal


def kod_czesci(zrodlo: ZrodloPrzychodu, stawka: Decimal) -> str:
    promile = stawka * _PROMIL
    # Stawka z ułamkiem promila nie miałaby kodu jednoznacznego, więc taka stawka jest błędem programu.
    if promile != promile.to_integral_value():
        raise ValueError(f"Stawka {stawka} nie ma całkowitej liczby promili i nie ma kodu części.")
    return f"{_prefiks(zrodlo)}_{int(promile)}"


class _CzescPodatnika(Protocol):
    # Opis części przychodu podatnika. Kształt wystarcza, żeby składać części ryczałtu bez importu modułu podatnika.
    @property
    def zrodlo(self) -> ZrodloPrzychodu: ...

    @property
    def stawka(self) -> Decimal: ...

    @property
    def przychod(self) -> Decimal: ...


class _PrzychodyPodatnika(Protocol):
    @property
    def czesci(self) -> tuple[_CzescPodatnika, ...]: ...


def czesci_z_przychodu(p: _PrzychodyPodatnika) -> tuple[CzescRyczaltu, ...]:
    sumy: dict[tuple[ZrodloPrzychodu, Decimal], Decimal] = {}
    for czesc in p.czesci:
        klucz = (czesc.zrodlo, czesc.stawka)
        sumy[klucz] = sumy.get(klucz, Decimal(0)) + czesc.przychod
    posortowane = sorted(sumy.items(), key=lambda para: _kolejnosc(para[0][0], para[0][1]))
    return tuple(
        CzescRyczaltu(kod_czesci(zrodlo, stawka), zrodlo, stawka, przychod)
        for (zrodlo, stawka), przychod in posortowane
    )


def _prefiks(zrodlo: ZrodloPrzychodu) -> str:
    match zrodlo:
        case ZrodloPrzychodu.DZIALALNOSC:
            return "D"
        case ZrodloPrzychodu.NAJEM_PRYWATNY:
            return "N"
        case _:
            assert_never(zrodlo)


def _kolejnosc(zrodlo: ZrodloPrzychodu, stawka: Decimal) -> tuple[int, Decimal]:
    # Części działalności idą przed najmem, a w każdym źródle rosnąco po stawce.
    pozycja = 0 if zrodlo is ZrodloPrzychodu.DZIALALNOSC else 1
    return pozycja, stawka
