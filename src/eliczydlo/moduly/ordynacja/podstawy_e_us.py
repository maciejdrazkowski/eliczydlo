"""Podstawy prawne pism automatycznych w e-US, wpłat i korekt bez odsetek oraz żądania JPK. Wspólne dla reguł i usługi."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Ustawa o KAS (DU/2016/1947) art. 35ca, 35cb i 35cc, wprowadzone ustawą DU/2026/1098 art. 42 pkt 2.
# Automatyczna akceptacja pisma z upływem terminu (ust. 4), zatwierdzenie i odrzucenie (ust. 5 i 6).
KAS_35CA_4 = Podstawa("DU/2016/1947", "art. 35ca ust. 4")
KAS_35CA_5 = Podstawa("DU/2016/1947", "art. 35ca ust. 5")
KAS_35CA_6 = Podstawa("DU/2016/1947", "art. 35ca ust. 6")
# Korekta organu: brak odsetek do upływu sprzeciwu (ust. 2) albo do własnej korekty złożonej wcześniej (ust. 3).
KAS_35CB_2 = Podstawa("DU/2016/1947", "art. 35cb ust. 2")
KAS_35CB_3 = Podstawa("DU/2016/1947", "art. 35cb ust. 3")
# Informacja o wpłacie w miesiąc po terminie (ust. 1) i brak odsetek przy wpłacie w 7 dni (ust. 3).
KAS_35CC_1 = Podstawa("DU/2016/1947", "art. 35cc ust. 1")
KAS_35CC_3 = Podstawa("DU/2016/1947", "art. 35cc ust. 3")

# Ordynacja podatkowa (DU/1997/926) art. 274 § 3: sprzeciw w 14 dni od doręczenia informacji o korekcie.
OP_274_3 = Podstawa("DU/1997/926", "art. 274 § 3")
# Ordynacja podatkowa art. 193a § 1a pkt 1: żądania nie obejmują faktur ustrukturyzowanych.
OP_193A_1A_1 = Podstawa("DU/1997/926", "art. 193a § 1a pkt 1")
