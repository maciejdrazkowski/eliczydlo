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
# Polityka: zasada ostrożności wolno pominąć tylko mikro i małej jednostce, a spółki kapitałowe są wyłączone.
# Zmiana polityki działa od pierwszego dnia roku obrotowego, niezależnie od daty uchwały.
UOR_7_2B = Podstawa("DU/1994/591", "art. 7 ust. 2b")
UOR_7_2C_2 = Podstawa("DU/1994/591", "art. 7 ust. 2c pkt 2")
UOR_8_2 = Podstawa("DU/1994/591", "art. 8 ust. 2")
# Rozliczenia w czasie: współmierność kosztów i przychodów przyszłych okresów. Ustawa nie podaje metody podziału na raty.
UOR_6_2 = Podstawa("DU/1994/591", "art. 6 ust. 2")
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
BIEZACO = Podstawa("DU/1994/591", "art. 24 ust. 5 pkt 3")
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
# Stan ustalony przy inwentaryzacji: różnica z dopisania i odpisania ruchów, które nastąpiły między spisem a dniem ustalenia stanu.
UOR_27_2 = Podstawa("DU/1994/591", "art. 27 ust. 2")
# Obowiązek ksiąg i dzień kursu progu: UoR art. 3 ust. 3 oraz PIT art. 24a ust. 4 do 6.
UOR_3_3 = Podstawa("DU/1994/591", "art. 3 ust. 3")
PIT_24A_4 = Podstawa("DU/1991/350", "art. 24a ust. 4")
PIT_24A_5 = Podstawa("DU/1991/350", "art. 24a ust. 5")
PIT_24A_6 = Podstawa("DU/1991/350", "art. 24a ust. 6")
# Układ sprawozdania: wynik netto z art. 42, bilans z art. 46, rachunek zysków i strat z art. 47, pominięcie pozycji z art. 50 ust. 3.
# Załączniki nr 1, 4 i 5 są w ustawie jako zestawy pozycji, więc każdy ma osobną stałą.
UOR_42_1_1 = Podstawa("DU/1994/591", "art. 42 ust. 1 pkt 1")
UOR_42_1_2 = Podstawa("DU/1994/591", "art. 42 ust. 1 pkt 2")
UOR_42_1_4 = Podstawa("DU/1994/591", "art. 42 ust. 1 pkt 4")
UOR_42_2 = Podstawa("DU/1994/591", "art. 42 ust. 2")
UOR_42_3 = Podstawa("DU/1994/591", "art. 42 ust. 3")
UOR_46_1 = Podstawa("DU/1994/591", "art. 46 ust. 1")
UOR_46_1A = Podstawa("DU/1994/591", "art. 46 ust. 1a")
UOR_46_2 = Podstawa("DU/1994/591", "art. 46 ust. 2")
UOR_46_5_1 = Podstawa("DU/1994/591", "art. 46 ust. 5 pkt 1")
UOR_46_5_4 = Podstawa("DU/1994/591", "art. 46 ust. 5 pkt 4")
UOR_46_5_5 = Podstawa("DU/1994/591", "art. 46 ust. 5 pkt 5")
UOR_47_1 = Podstawa("DU/1994/591", "art. 47 ust. 1")
UOR_47_2 = Podstawa("DU/1994/591", "art. 47 ust. 2")
UOR_47_4_1 = Podstawa("DU/1994/591", "art. 47 ust. 4 pkt 1")
UOR_47_4_4 = Podstawa("DU/1994/591", "art. 47 ust. 4 pkt 4")
UOR_47_4_5 = Podstawa("DU/1994/591", "art. 47 ust. 4 pkt 5")
UOR_50_3 = Podstawa("DU/1994/591", "art. 50 ust. 3")
UOR_ZAL_1 = Podstawa("DU/1994/591", "zał. 1")
UOR_ZAL_4 = Podstawa("DU/1994/591", "zał. 4")
UOR_ZAL_5 = Podstawa("DU/1994/591", "zał. 5")
# Zestawienia: dziennik i zestawienie muszą zgadzać się po stronach, a numeracja dekretów jest ciągła.
UOR_13_5 = Podstawa("DU/1994/591", "art. 13 ust. 5")
UOR_14_1 = Podstawa("DU/1994/591", "art. 14 ust. 1")
UOR_14_2 = Podstawa("DU/1994/591", "art. 14 ust. 2")
UOR_18_1_3 = Podstawa("DU/1994/591", "art. 18 ust. 1 pkt 3")
UOR_24_3 = Podstawa("DU/1994/591", "art. 24 ust. 3")
# Waluty obce: wycena na dzień bilansowy według średniego kursu NBP z art. 30 ust. 1 pkt 1 i operacje według kursu z ust. 2.
# Różnice kursowe z wyceny idą do przychodów i kosztów finansowych z ust. 4.
UOR_30_1_1 = Podstawa("DU/1994/591", "art. 30 ust. 1 pkt 1")
UOR_30_2_1 = Podstawa("DU/1994/591", "art. 30 ust. 2 pkt 1")
UOR_30_2_2 = Podstawa("DU/1994/591", "art. 30 ust. 2 pkt 2")
UOR_30_4 = Podstawa("DU/1994/591", "art. 30 ust. 4")
