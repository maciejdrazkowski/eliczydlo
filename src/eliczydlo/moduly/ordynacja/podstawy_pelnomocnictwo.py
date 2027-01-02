"""Podstawy prawne pełnomocnictw: stałe cytowane w regułach i usłudze. Bez liczenia."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Art. 138d § 3 Ordynacji: pełnomocnictwo ogólne składa się na piśmie elektronicznym, papier tylko przy problemach technicznych.
OP_138D_3 = Podstawa("DU/1997/926", "art. 138d § 3", "wyłącznie na piśmie utrwalonym w postaci elektronicznej")

# Art. 138i § 1: ogólne wywołuje skutek od dnia wpływu do Centralnego Rejestru.
OP_138I_1 = Podstawa("DU/1997/926", "art. 138i § 1")

# Art. 138i § 2: pozostałe pełnomocnictwa wywołują skutek od dnia zawiadomienia organu.
OP_138I_2 = Podstawa("DU/1997/926", "art. 138i § 2")

# Art. 138i § 3: pełnomocnik, który wypowiedział, działa jeszcze dwa tygodnie, chyba że mocodawca go zwolni.
OP_138I_3 = Podstawa("DU/1997/926", "art. 138i § 3")

# Art. 80a § 1 i 2: pełnomocnik może podpisać deklarację, ale potrzebuje osobnego pełnomocnictwa do jej podpisywania.
OP_80A_1 = Podstawa("DU/1997/926", "art. 80a § 1")

# Wzory od 1.10.2026: ogólne z DU/2026/1220, szczególne i do doręczeń z DU/2026/1275.
WZOR_OGOLNY = Podstawa("DU/2026/1220", "§ 1 pkt 1")
WZOR_SZCZEGOLNY = Podstawa("DU/2026/1275", "§ 1")
WZOR_OD_1_10_2026 = Podstawa("DU/2026/1220", "§ 3")
WZOR_SZCZEGOLNY_OD_1_10_2026 = Podstawa("DU/2026/1275", "§ 3")
