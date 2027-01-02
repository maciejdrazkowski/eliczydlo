"""Stałe `Podstawa` schematów podatkowych: obowiązek stosowania, wyłączenia i przepisy przejściowe."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Rozdział 11a Ordynacji obejmuje każdą formę, a VAT i akcyzę wyłącza art. 86a § 1.
ORD_86A_1 = Podstawa("DU/1997/926", "art. 86a § 1")
# Informacja o stosowaniu schematu do końca czwartego miesiąca po roku, art. 86j § 1.
ORD_86J_1 = Podstawa("DU/1997/926", "art. 86j § 1")
# Dzień wolny od pracy przesuwa termin na następny dzień roboczy, art. 12 § 5.
ORD_12_5 = Podstawa("DU/1997/926", "art. 12 § 5")

# Zmiany ustawy z 29.05.2026, DU/2026/846: przepisy przejściowe, od kiedy stosuje się nowy termin i brak obowiązku.
MDR_2026_24 = Podstawa("DU/2026/846", "art. 24")
MDR_2026_25 = Podstawa("DU/2026/846", "art. 25")
MDR_2026_26 = Podstawa("DU/2026/846", "art. 26")
MDR_2026_35 = Podstawa("DU/2026/846", "art. 35")
