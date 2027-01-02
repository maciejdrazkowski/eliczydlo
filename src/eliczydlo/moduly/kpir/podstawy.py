"""Stałe podstaw prawnych modułu KPiR. Reguły cytują je przy każdym ustaleniu i kwocie."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Obowiązek przesłania księgi i terminy wynikają z art. 24a ust. 1e oraz ust. 1 i 3 ustawy o PIT.
PIT_24A_1 = Podstawa("DU/1991/350", "art. 24a ust. 1")
PIT_24A_1E = Podstawa("DU/1991/350", "art. 24a ust. 1e")
PIT_24A_3 = Podstawa("DU/1991/350", "art. 24a ust. 3")
PIT_24_2 = Podstawa("DU/1991/350", "art. 24 ust. 2")

# Granica błędów w księdze, rozporządzenie o prowadzeniu podatkowej księgi przychodów i rozchodów.
R_4_4 = Podstawa("DU/2025/1299", "§ 4 ust. 4 pkt 1")

# Wycena spisu z natury: cena w złotych i groszach, towar obcy, wyceny według rodzaju składnika i obniżka.
R_21_2 = Podstawa("DU/2025/1299", "§ 21 ust. 2")
R_21_3 = Podstawa("DU/2025/1299", "§ 21 ust. 3")
R_22_1 = Podstawa("DU/2025/1299", "§ 22 ust. 1")
R_22_2 = Podstawa("DU/2025/1299", "§ 22 ust. 2")
R_22_3 = Podstawa("DU/2025/1299", "§ 22 ust. 3")
R_22_4 = Podstawa("DU/2025/1299", "§ 22 ust. 4")
R_22_5 = Podstawa("DU/2025/1299", "§ 22 ust. 5")
R_22_8 = Podstawa("DU/2025/1299", "§ 22 ust. 8")
# Wskaźnik kosztów ubocznych zakupu, objaśnienia do podatkowej księgi przychodów i rozchodów.
OBJ_21 = Podstawa("DU/2025/1299", "zał. 1 poz. 21")
OBJ_22 = Podstawa("DU/2025/1299", "zał. 1 poz. 22")
OBJ19_22 = Podstawa("DU/2019/2544", "zał. 1 poz. 22")

# Stawki z Wykazu i ich zmiana: podwyższenie (ust. 2 do 4), obniżenie (ust. 5), jeden współczynnik (ust. 6),
# ryczałt (ust. 8 pkt 2) i termin decyzji (ust. 9).
PIT_22I_2 = Podstawa("DU/1991/350", "art. 22i ust. 2")
PIT_22I_2_1A = Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 1 lit. a")
PIT_22I_2_1B = Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 1 lit. b")
PIT_22I_2_2 = Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 2")
PIT_22I_2_3 = Podstawa("DU/1991/350", "art. 22i ust. 2 pkt 3")
PIT_22I_3 = Podstawa("DU/1991/350", "art. 22i ust. 3")
PIT_22I_4 = Podstawa("DU/1991/350", "art. 22i ust. 4")
PIT_22I_5 = Podstawa("DU/1991/350", "art. 22i ust. 5")
PIT_22I_6 = Podstawa("DU/1991/350", "art. 22i ust. 6")
PIT_22I_8_2 = Podstawa("DU/1991/350", "art. 22i ust. 8 pkt 2")
PIT_22I_9 = Podstawa("DU/1991/350", "art. 22i ust. 9")

# Wartości niematerialne i prawne: okres z pkt 1 do 4, umowa krótsza (ust. 2), stawka na cały okres (ust. 3)
# i stawka lokalu użytkowego (ust. 4). Przy lokalu wartość z wzoru z art. 22g ust. 10 obniża stawkę.
PIT_22M_1_1 = Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 1")
PIT_22M_1_2 = Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 2")
PIT_22M_1_3 = Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 3")
PIT_22M_1_4 = Podstawa("DU/1991/350", "art. 22m ust. 1 pkt 4")
PIT_22M_2 = Podstawa("DU/1991/350", "art. 22m ust. 2")
PIT_22M_3 = Podstawa("DU/1991/350", "art. 22m ust. 3")
PIT_22M_4 = Podstawa("DU/1991/350", "art. 22m ust. 4")
PIT_22G_10 = Podstawa("DU/1991/350", "art. 22g ust. 10")

# Wartość firmy podlega amortyzacji z mocy art. 22b ust. 2; od 2027 r. zmienia to ustawa z 2026 r.
PIT_22B_2_1 = Podstawa("DU/1991/350", "art. 22b ust. 2 pkt 1")
PIT_22B_2_1A = Podstawa("DU/1991/350", "art. 22b ust. 2 pkt 1a")
ZMIANA_WARTOSC_FIRMY_2027 = Podstawa("DU/2026/1585", "art. 1 pkt 7")

# Klasyfikacja Środków Trwałych: grupy, podgrupy i rodzaje, którymi oznacza się składnik w ewidencji.
KST_ZAL_1 = Podstawa("DU/2016/1864", "zał. 1")

# Ewidencja przebiegu pojazdu do kosztów (art. 23 ust. 5 i 7) i jej wymagane treści w ustawie o PIT.
PIT_23_5 = Podstawa("DU/1991/350", "art. 23 ust. 5")
PIT_23_7 = Podstawa("DU/1991/350", "art. 23 ust. 7")

# Ewidencja przebiegu pojazdu w VAT (art. 86a ust. 5 pkt 2 lit. b, ust. 7 i 8) i wyjątek dla pojazdów specjalnych.
VAT_86A_5_2B = Podstawa("DU/2004/535", "art. 86a ust. 5 pkt 2 lit. b")
VAT_86A_7 = Podstawa("DU/2004/535", "art. 86a ust. 7")
VAT_86A_8 = Podstawa("DU/2004/535", "art. 86a ust. 8")
ROZP_709_2 = Podstawa("DU/2014/709", "§ 2")
ROZP_709_2_1 = Podstawa("DU/2014/709", "§ 2 pkt 1")
ROZP_709_2_2 = Podstawa("DU/2014/709", "§ 2 pkt 2")
ROZP_709_2_3 = Podstawa("DU/2014/709", "§ 2 pkt 3")

# Kwalifikacja składnika: środki trwałe i wartości niematerialne i prawne o okresie używania dłuższym niż rok
# (art. 22a ust. 1 i art. 22b ust. 1), brak amortyzacji gruntów, mieszkań i dzieł sztuki (art. 22c).
PIT_22A_1 = Podstawa("DU/1991/350", "art. 22a ust. 1")
PIT_22B_1 = Podstawa("DU/1991/350", "art. 22b ust. 1")
PIT_22C = Podstawa("DU/1991/350", "art. 22c")
# Wartość początkowa do 10 000 zł można zaliczyć do kosztów, a ewidencja i ujawnienie mają termin (art. 22d, 22f ust. 3,
# art. 22n ust. 4).
PIT_22D_1 = Podstawa("DU/1991/350", "art. 22d ust. 1")
PIT_22D_2 = Podstawa("DU/1991/350", "art. 22d ust. 2")
PIT_22F_3 = Podstawa("DU/1991/350", "art. 22f ust. 3")
PIT_22N_4 = Podstawa("DU/1991/350", "art. 22n ust. 4")
# Zbycie po likwidacji działalności prowadzonej samodzielnie albo składnika otrzymanego w związku z likwidacją spółki
# nie wymaga prowadzenia księgi (art. 24a ust. 3 pkt 4).
PIT_24A_3_4A = Podstawa("DU/1991/350", "art. 24a ust. 3 pkt 4 lit. a")
PIT_24A_3_4B = Podstawa("DU/1991/350", "art. 24a ust. 3 pkt 4 lit. b")

# Zawieszenie działalności: składniki nie podlegają amortyzacji od miesiąca po zawieszeniu (art. 22c pkt 5).
PIT_22C_5 = Podstawa("DU/1991/350", "art. 22c pkt 5")

# Odpisy liniowe: początek od miesiąca po wprowadzeniu, koniec w miesiącu zrównania albo zbycia (art. 22h ust. 1 pkt 1),
# sezon (pkt 3), ujawnienie (pkt 4) i limit pierwszego roku przy ratach (ust. 4).
PIT_22H_1_1 = Podstawa("DU/1991/350", "art. 22h ust. 1 pkt 1")
PIT_22H_1_3 = Podstawa("DU/1991/350", "art. 22h ust. 1 pkt 3")
PIT_22H_1_4 = Podstawa("DU/1991/350", "art. 22h ust. 1 pkt 4")
PIT_22H_4 = Podstawa("DU/1991/350", "art. 22h ust. 4")

# Indywidualna stawka: okres nie krótszy niż ustawowy, warunki używania i ulepszenia, budynki i inwestycje w obcych
# środkach (art. 22j ust. 1 do 4).
PIT_22J_1 = Podstawa("DU/1991/350", "art. 22j ust. 1")
PIT_22J_1_1 = Podstawa("DU/1991/350", "art. 22j ust. 1 pkt 1")
PIT_22J_1_2 = Podstawa("DU/1991/350", "art. 22j ust. 1 pkt 2")
PIT_22J_1_3 = Podstawa("DU/1991/350", "art. 22j ust. 1 pkt 3")
PIT_22J_1_3_A = Podstawa("DU/1991/350", "art. 22j ust. 1 pkt 3 lit. a")
PIT_22J_1_3_B = Podstawa("DU/1991/350", "art. 22j ust. 1 pkt 3 lit. b")
PIT_22J_1_4 = Podstawa("DU/1991/350", "art. 22j ust. 1 pkt 4")
PIT_22J_2_1 = Podstawa("DU/1991/350", "art. 22j ust. 2 pkt 1")
PIT_22J_2_2 = Podstawa("DU/1991/350", "art. 22j ust. 2 pkt 2")
PIT_22J_3_1 = Podstawa("DU/1991/350", "art. 22j ust. 3 pkt 1")
PIT_22J_3_2 = Podstawa("DU/1991/350", "art. 22j ust. 3 pkt 2")
PIT_22J_4 = Podstawa("DU/1991/350", "art. 22j ust. 4")
