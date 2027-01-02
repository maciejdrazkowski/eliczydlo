"""Podstawy prawne roku obrotowego: ustawa o rachunkowości, CIT i Ordynacja podatkowa."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.podstawa import Podstawa

# Od tej daty znane są przepisy ustawy o rachunkowości, na które powołują się reguły korekt i uproszczeń formy.
OD = date(2026, 3, 26)

ROK = Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 9")
ROK_CIT = Podstawa("DU/1992/86", "art. 8 ust. 3")
# Łączenie roku z następnym: ust. 2 daje zasadę, ust. 2a dopuszcza ją przy starcie w drugiej połowie roku.
ROK_LACZONY = (Podstawa("DU/1992/86", "art. 8 ust. 2"), Podstawa("DU/1992/86", "art. 8 ust. 2a"))
ROK_KALENDARZOWY = Podstawa("DU/1997/926", "art. 11")
ROK_LIKWIDACJI = Podstawa("DU/1992/86", "art. 8 ust. 6")

# Zakres ustawy o rachunkowości: art. 2 określa, kto prowadzi księgi rachunkowe.
UOR_2_1_1 = Podstawa("DU/1994/591", "art. 2 ust. 1 pkt 1")
UOR_2_1_2 = Podstawa("DU/1994/591", "art. 2 ust. 1 pkt 2")
UOR_2_2 = Podstawa("DU/1994/591", "art. 2 ust. 2")
# Korekta błędów dowodem z zapisami tylko dodatnimi albo tylko ujemnymi. Program komputerowy nie poprawia przez skreślenie.
UOR_25_1_2 = Podstawa("DU/1994/591", "art. 25 ust. 1 pkt 2")
UOR_25_2 = Podstawa("DU/1994/591", "art. 25 ust. 2")
# Uproszczenia formy: wyłączenie spółek kapitałowych z art. 32 ust. 8 pkt 2 i art. 39 ust. 7 pkt 2 rozstrzyga o formie.
UOR_32_7 = Podstawa("DU/1994/591", "art. 32 ust. 7")
UOR_32_8_2 = Podstawa("DU/1994/591", "art. 32 ust. 8 pkt 2")
UOR_39_6 = Podstawa("DU/1994/591", "art. 39 ust. 6")
UOR_39_7_2 = Podstawa("DU/1994/591", "art. 39 ust. 7 pkt 2")
