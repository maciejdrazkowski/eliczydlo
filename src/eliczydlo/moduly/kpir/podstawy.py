"""Stałe podstaw prawnych modułu KPiR. Reguły cytują je przy każdym ustaleniu i kwocie."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Obowiązek przesłania księgi i terminy wynikają z art. 24a ust. 1e oraz ust. 1 i 3 ustawy o PIT.
PIT_24A_1 = Podstawa("DU/1991/350", "art. 24a ust. 1")
PIT_24A_1E = Podstawa("DU/1991/350", "art. 24a ust. 1e")
PIT_24A_3 = Podstawa("DU/1991/350", "art. 24a ust. 3")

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

# Klasyfikacja Środków Trwałych: grupy, podgrupy i rodzaje, którymi oznacza się składnik w ewidencji.
KST_ZAL_1 = Podstawa("DU/2016/1864", "zał. 1")
