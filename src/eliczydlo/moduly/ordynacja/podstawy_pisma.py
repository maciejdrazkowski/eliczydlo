"""Podstawy prawne pism organu: doręczenia elektroniczne, konto w e-Urzędzie Skarbowym i awizo. Wspólne dla reguł i usługi."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Ustawa o doręczeniach elektronicznych (DU/2020/2320) art. 41 ust. 1 pkt 3: pismo nieodebrane w 14 dniach od wpływu.
DOR_41_1_PKT_3 = Podstawa("DU/2020/2320", "art. 41 ust. 1 pkt 3")

# Ustawa o doręczeniach elektronicznych (DU/2020/2320) art. 42 ust. 2: fikcja w dniu po upływie 14 dni od wpływu.
DOR_42_2 = Podstawa("DU/2020/2320", "art. 42 ust. 2")

# Ustawa o KAS (DU/2016/1947, tekst DU/2026/1492) art. 35d ust. 1 i 4: konto w e-US i chwila złożenia pisma.
KAS_35D_1 = Podstawa("DU/2016/1947", "art. 35d ust. 1")
KAS_35D_4 = Podstawa("DU/2016/1947", "art. 35d ust. 4")

# Ustawa o KAS art. 35e ust. 4 pkt 2 (od dnia po zgodzie, gdy pismo nie jest automatyczne) i ust. 10 pkt 1 (czternaście dni na odbiór).
KAS_35E_4_PKT_2 = Podstawa("DU/2016/1947", "art. 35e ust. 4 pkt 2")
KAS_35E_10_PKT_1 = Podstawa("DU/2016/1947", "art. 35e ust. 10 pkt 1")
# Ustawa o KAS art. 35e ust. 10 pkt 2: pismo nieodebrane w okresie uznaje się za doręczone z upływem jego ostatniego dnia.
KAS_35E_10_PKT_2 = Podstawa("DU/2016/1947", "art. 35e ust. 10 pkt 2")

# Ordynacja podatkowa (DU/1997/926) art. 148 § 1 (pismo osobie fizycznej pod adresem, wręczenie), art. 150 § 4 (awizo) i art. 153 § 2 (odmowa przyjęcia).
OP_148_1 = Podstawa("DU/1997/926", "art. 148 § 1")
OP_150_4 = Podstawa("DU/1997/926", "art. 150 § 4")
OP_153_2 = Podstawa("DU/1997/926", "art. 153 § 2")
