"""Stałe `Podstawa` modułu CIT. Dopisuje je każdy krok swoim fragmentem, a tekst aktów jest w DU/1992/86 (t.j. 2026 poz. 554)."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Usługi o niskiej wartości dodanej, art. 11f.
CIT_11F_1 = Podstawa("DU/1992/86", "art. 11f ust. 1")
CIT_11F_1_1 = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 1")
CIT_11F_1_1A = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 1 lit. a")
CIT_11F_1_1B = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 1 lit. b")
CIT_11F_1_2 = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 2")
CIT_11F_1_3 = Podstawa("DU/1992/86", "art. 11f ust. 1 pkt 3")
CIT_11F_2 = Podstawa("DU/1992/86", "art. 11f ust. 2")
CIT_11F_2_1 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 1")
CIT_11F_2_2 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 2")
CIT_11F_2_3 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 3")
CIT_11F_2_4 = Podstawa("DU/1992/86", "art. 11f ust. 2 pkt 4")

# Pożyczki, art. 11g.
CIT_11G_1_1 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 1")
CIT_11G_1_2 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 2")
CIT_11G_1_3 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 3")
CIT_11G_1_4 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 4")
CIT_11G_1_5 = Podstawa("DU/1992/86", "art. 11g ust. 1 pkt 5")
# Stopa zmienna od roku podatkowego rozpoczętego po 31.12.2026.
CIT_11G_STOPA = Podstawa("DU/2026/1585", "art. 4 ust. 2 pkt 1")

# Wyłączenia z lokalnej dokumentacji cen transferowych: usługi i pożyczki, art. 11n.
CIT_11N_11 = Podstawa("DU/1992/86", "art. 11n pkt 11")
CIT_11N_12 = Podstawa("DU/1992/86", "art. 11n pkt 12")
