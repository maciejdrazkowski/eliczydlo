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
