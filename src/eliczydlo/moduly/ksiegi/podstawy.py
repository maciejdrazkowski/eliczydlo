"""Podstawy prawne roku obrotowego: ustawa o rachunkowości, CIT i Ordynacja podatkowa."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.podstawa import Podstawa

# Od tej daty znane są przepisy ustawy o rachunkowości, na które powołują się reguły korekt i inwentaryzacji.
# Polityka, ostrożność, uproszczenia formy i dekret zaczynają się wcześniej, od 2.11.2022, i mają własne stałe OD.
OD = date(2026, 3, 26)

ROK = Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 9")
ROK_CIT = Podstawa("DU/1992/86", "art. 8 ust. 3")
# Łączenie roku z następnym dla podatnika CIT: ust. 2 daje zasadę, ust. 2a dopuszcza ją przy starcie w drugiej połowie roku.
ROK_LACZONY_CIT = (Podstawa("DU/1992/86", "art. 8 ust. 2"), Podstawa("DU/1992/86", "art. 8 ust. 2a"))
# Spółka cywilna i JDG nie płacą CIT, więc łączenie wynika tylko z definicji roku obrotowego w ustawie o rachunkowości.
ROK_LACZONY_BEZ_CIT = (ROK,)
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
# Polityka: zasada ostrożności wolno pominąć tylko mikro i małej jednostce, a spółki kapitałowe są wyłączone.
# Zmiana polityki działa od pierwszego dnia roku obrotowego, niezależnie od daty uchwały.
UOR_7_2B = Podstawa("DU/1994/591", "art. 7 ust. 2b")
UOR_7_2C_2 = Podstawa("DU/1994/591", "art. 7 ust. 2c pkt 2")
UOR_8_2 = Podstawa("DU/1994/591", "art. 8 ust. 2")
# Dekret: każdy punkt reguły ma podstawę z ustawy o rachunkowości, a nazwa mówi, czego dotyczy.
# Rodzaje dowodów (zbiorczy, zastępczy, korygujący) mają własne przepisy, więc każdy ma osobną stałą.
CHRONOLOGIA = Podstawa("DU/1994/591", "art. 4 ust. 3 pkt 2")
TRESC = Podstawa("DU/1994/591", "art. 23 ust. 2")
ZNAKI = Podstawa("DU/1994/591", "art. 25 ust. 1 pkt 2")
ZDARZENIE = Podstawa("DU/1994/591", "art. 20 ust. 1")
ZBIORCZE = Podstawa("DU/1994/591", "art. 20 ust. 3 pkt 1")
KORYGUJACE = Podstawa("DU/1994/591", "art. 20 ust. 3 pkt 2")
ZASTEPCZE = Podstawa("DU/1994/591", "art. 20 ust. 4")
DEKRETACJA = Podstawa("DU/1994/591", "art. 21 ust. 1 pkt 6")
PODWOJNY = Podstawa("DU/1994/591", "art. 15 ust. 1")
KURS = Podstawa("DU/1994/591", "art. 21 ust. 3")
W_WALUCIE = Podstawa("DU/1994/591", "art. 23 ust. 3")
# Pkt 3 dotyczy tylko wpłat i wypłat gotówką, czekami i wekslami obcymi oraz obrotu detalicznego i gastronomii.
# Dla pozostałych zapisów bieżące prowadzenie ksiąg wyznaczają pkt 1 i 2, a zapis w okresie art. 20 ust. 1.
BIEZACO = Podstawa("DU/1994/591", "art. 24 ust. 5 pkt 3")
BIEZACO_PKT_1 = Podstawa("DU/1994/591", "art. 24 ust. 5 pkt 1")
BIEZACO_PKT_2 = Podstawa("DU/1994/591", "art. 24 ust. 5 pkt 2")
# Inwentaryzacja: metody z art. 26 ust. 1 pkt 1 do 3, okno i częstotliwość z ust. 3, koniec działalności z ust. 4 i odstąpienie z ust. 5.
UOR_26_1 = Podstawa("DU/1994/591", "art. 26 ust. 1")
UOR_26_1_1 = Podstawa("DU/1994/591", "art. 26 ust. 1 pkt 1")
UOR_26_1_2 = Podstawa("DU/1994/591", "art. 26 ust. 1 pkt 2")
UOR_26_1_3 = Podstawa("DU/1994/591", "art. 26 ust. 1 pkt 3")
UOR_26_3_1 = Podstawa("DU/1994/591", "art. 26 ust. 3 pkt 1")
UOR_26_3_2 = Podstawa("DU/1994/591", "art. 26 ust. 3 pkt 2")
UOR_26_3_3 = Podstawa("DU/1994/591", "art. 26 ust. 3 pkt 3")
UOR_26_4 = Podstawa("DU/1994/591", "art. 26 ust. 4")
UOR_26_5_2 = Podstawa("DU/1994/591", "art. 26 ust. 5 pkt 2")
UOR_26_5_3 = Podstawa("DU/1994/591", "art. 26 ust. 5 pkt 3")
UOR_12_3B = Podstawa("DU/1994/591", "art. 12 ust. 3b")
# Obowiązek ksiąg i dzień kursu progu: UoR art. 3 ust. 3 oraz PIT art. 24a ust. 4 do 6.
UOR_3_3 = Podstawa("DU/1994/591", "art. 3 ust. 3")
PIT_24A_4 = Podstawa("DU/1991/350", "art. 24a ust. 4")
PIT_24A_5 = Podstawa("DU/1991/350", "art. 24a ust. 5")
PIT_24A_6 = Podstawa("DU/1991/350", "art. 24a ust. 6")
