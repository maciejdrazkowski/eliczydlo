"""Podstawy ustawy o VAT i aktów zmieniających, cytowane w regułach modułu vat."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.podstawa import Podstawa

# Od tej daty obowiązują reguły wprowadzone ustawą z 2025 r. Starsze okresy wymagają przeczytania starszego tekstu.
OD = date(2026, 1, 1)
# Od 1.01.2027 zmienia się zakres przemieszczenia własnych towarów do UE i limit z nim związany.
OD_2027 = date(2027, 1, 1)

VAT_113_1 = Podstawa("DU/2004/535", "art. 113 ust. 1")
VAT_113_1A = Podstawa("DU/2004/535", "art. 113 ust. 1a")
VAT_113_9 = Podstawa("DU/2004/535", "art. 113 ust. 9")
VAT_113_10 = Podstawa("DU/2004/535", "art. 113 ust. 10")
VAT_113_11 = Podstawa("DU/2004/535", "art. 113 ust. 11")
VAT_113_12 = Podstawa("DU/2004/535", "art. 113 ust. 12")
P_2_1 = Podstawa("DU/2025/896", "art. 2 ust. 1")
P_2_2 = Podstawa("DU/2025/896", "art. 2 ust. 2")
Z_5 = Podstawa("DU/2026/1270", "art. 5")
