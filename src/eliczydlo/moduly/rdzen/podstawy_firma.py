"""Stałe podstaw zgłoszenia zmiany danych firmy: CEIDG, NIP i KRS."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

CEIDG_15_1_1A = Podstawa("DU/2018/647", "art. 15 ust. 1 pkt 1 lit. a")
CEIDG_15_1_1B = Podstawa("DU/2018/647", "art. 15 ust. 1 pkt 1 lit. b")
CEIDG_15_1_3 = Podstawa("DU/2018/647", "art. 15 ust. 1 pkt 3")
CEIDG_6_3_2 = Podstawa("DU/2018/647", "art. 6 ust. 3 pkt 2")
NIP_5_2B_2 = Podstawa("DU/1995/702", "art. 5 ust. 2b pkt 2")
NIP_5_3 = Podstawa("DU/1995/702", "art. 5 ust. 3")
NIP_5_4 = Podstawa("DU/1995/702", "art. 5 ust. 4")
NIP_9_1 = Podstawa("DU/1995/702", "art. 9 ust. 1")
# W tekście DU/2024/979 art. 22 nie dzieli się na ustępy, więc jednostka to cały artykuł.
KRS_22_1 = Podstawa("DU/1997/769", "art. 22")
