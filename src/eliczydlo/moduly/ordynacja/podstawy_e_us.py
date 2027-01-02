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

# Ordynacja podatkowa (DU/1997/926) art. 274 § 2: informacja o przyczynie korekty, którą organ doręcza podatnikowi.
OP_274_2 = Podstawa("DU/1997/926", "art. 274 § 2")
# Ordynacja podatkowa art. 274 § 3: sprzeciw w 14 dni od doręczenia informacji o korekcie.
OP_274_3 = Podstawa("DU/1997/926", "art. 274 § 3")
# Ordynacja podatkowa art. 12 § 1: przy liczeniu terminu w dniach nie uwzględnia się dnia zdarzenia.
OP_12_1 = Podstawa("DU/1997/926", "art. 12 § 1")
# Ordynacja podatkowa art. 193a § 1: organ może żądać ksiąg i dowodów prowadzonych programem w postaci elektronicznej.
OP_193A_1 = Podstawa("DU/1997/926", "art. 193a § 1")
# Ordynacja podatkowa art. 193a § 1a: żądania nie obejmują faktur ustrukturyzowanych, także przed 1.02.2026, gdy § 1a nie ma punktów.
OP_193A_1A = Podstawa("DU/1997/926", "art. 193a § 1a")
# Ordynacja podatkowa art. 193a § 1a pkt 1 od 1.02.2026: żądania nie obejmują faktur ustrukturyzowanych.
OP_193A_1A_1 = Podstawa("DU/1997/926", "art. 193a § 1a pkt 1")
# Ustawa z 3.07.2026 (DU/2026/1098) art. 46: wchodzi w życie 1.01.2027, więc pisma automatyczne działają od tego dnia.
OP_46 = Podstawa("DU/2026/1098", "art. 46")
