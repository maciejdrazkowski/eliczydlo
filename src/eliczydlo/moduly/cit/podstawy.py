"""Stałe `Podstawa` modułu CIT. Dopisuje je każdy krok swoim fragmentem, a tekst aktów jest w DU/1992/86 (t.j. 2026 poz. 554)."""

from __future__ import annotations

from datetime import date

from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.wybor import Brak, Gdy, Stan

# Początek tekstu DU/2026/554, od którego program zna brzmienie art. 8 i art. 28h ustawy o CIT.
OD_ROKU_PODATKOWEGO = date(2026, 3, 18)
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)

# Rok podatkowy i jego granice, art. 8.
CIT_8_1 = Podstawa("DU/1992/86", "art. 8 ust. 1")
CIT_8_2 = Podstawa("DU/1992/86", "art. 8 ust. 2")
CIT_8_2A = Podstawa("DU/1992/86", "art. 8 ust. 2a")
CIT_8_3 = Podstawa("DU/1992/86", "art. 8 ust. 3")
CIT_8_6 = Podstawa("DU/1992/86", "art. 8 ust. 6")

# Podatnicy CIT, art. 1 ust. 1. JDG i spółka cywilna nie są podatnikami tego podatku.
CIT_1_1 = Podstawa("DU/1992/86", "art. 1 ust. 1")
# Podatnik na ryczałcie nie podlega zasadom ogólnym, art. 28h ust. 1.
CIT_28H_1 = Podstawa("DU/1992/86", "art. 28h ust. 1")

# Wspólne odmowy zapisane raz, bo każdy wybór modułu CIT odmawia tym samym kodem i tekstem.
BRAK_FORMA = Brak(
    gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)),
    stan=Stan.NIE_DOTYCZY,
    kod="cit.nie_podatnik",
    komunikat="Ta firma nie płaci CIT.",
    co_dalej="Sprawdź formę firmy w ustawieniach.",
    okno=_OKNO_OD_ROKU,
    przepisy=(CIT_1_1,),
)
BRAK_RYCZALT = Brak(
    gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT_ESTONSKI,)),
    stan=Stan.NIE_DOTYCZY,
    kod="cit.podatnik_na_ryczalcie",
    komunikat="Spółka jest na ryczałcie od dochodów spółek, więc nie liczy tego podatku.",
    co_dalej="Otwórz ryczałt od dochodów spółek.",
    okno=_OKNO_OD_ROKU,
    przepisy=(CIT_28H_1,),
)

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
