"""Podstawy prawne pism organu: doręczenia elektroniczne, konto w e-Urzędzie Skarbowym i awizo. Wspólne dla reguł i usługi."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Ustawa o doręczeniach elektronicznych (DU/2020/2320) art. 42 ust. 2: fikcja w dniu po upływie 14 dni od wpływu.
DOR_42_2 = Podstawa("DU/2020/2320", "art. 42 ust. 2")

# Ustawa o KAS (DU/2016/1947, tekst DU/2026/1492) art. 35d ust. 1 i 4: konto w e-US i chwila złożenia pisma.
KAS_35D_1 = Podstawa("DU/2016/1947", "art. 35d ust. 1")
KAS_35D_4 = Podstawa("DU/2016/1947", "art. 35d ust. 4")

# Ustawa o KAS art. 35e ust. 4 (zgoda na doręczenia) i ust. 10 pkt 1 (czternaście dni na odbiór).
KAS_35E_4 = Podstawa("DU/2016/1947", "art. 35e ust. 4")
KAS_35E_10_PKT_1 = Podstawa("DU/2016/1947", "art. 35e ust. 10 pkt 1")

# Ordynacja podatkowa (DU/1997/926) art. 150 § 4 (awizo) i art. 153 § 2 (doręczenie do rąk albo odmowa).
OP_150_4 = Podstawa("DU/1997/926", "art. 150 § 4")
OP_153_2 = Podstawa("DU/1997/926", "art. 153 § 2")
