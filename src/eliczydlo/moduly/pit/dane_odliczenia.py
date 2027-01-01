"""Dane odliczenia wpłat na IKZE od dochodu: wejście reguły `pit.odliczenie_ikze`."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class DaneIkze:
    # Suma wpłat na IKZE w roku bez wypłat transferowych. Ujemnej sumy reguła nie przyjmuje.
    wplaty: Decimal
    # Osoba prowadziła pozarolniczą działalność choćby część roku, art. 8 ust. 6 ustawy o systemie ubezpieczeń
    # społecznych. Wtedy obowiązuje wyższy limit.
    prowadzi_dzialalnosc: bool
