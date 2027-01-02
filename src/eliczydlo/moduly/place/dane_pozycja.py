"""Dane pozycji listy płac i minimów: kwoty jednej wypłaty oraz godziny albo wymiar etatu z umowy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DanePozycji:
    # Składki i fundusze są już policzone w krokach 1-3 i 1-5, więc tu wchodzą jako kwoty.
    wynagrodzenie: Decimal  # brutto razem z wynagrodzeniem chorobowym 331 i ekwiwalentem; samochód i inna natura nie wchodzą
    zasilki: Decimal  # finansowane przez ZUS, więc w kosztach pracodawcy ich nie ma
    skladki_ubezpieczonego: Decimal
    zdrowotna: Decimal
    podatek: Decimal
    ppk_uczestnika: Decimal
    skladki_platnika: Decimal
    fp_fs: Decimal
    fgsp: Decimal
    ppk_pracodawcy: Decimal


@dataclass(frozen=True, slots=True)
class DaneGodzinowe:
    wynagrodzenie: Decimal
    godziny: Decimal
    wylaczone: bool  # wyłączenie z art. 8d ustawy o minimalnym wynagrodzeniu, odpowiedź na pozycji


@dataclass(frozen=True, slots=True)
class DaneMiesieczne:
    wynagrodzenie: Decimal
    wymiar_licznik: int  # wymiar etatu z umowy, np. 1/2
    wymiar_mianownik: int
