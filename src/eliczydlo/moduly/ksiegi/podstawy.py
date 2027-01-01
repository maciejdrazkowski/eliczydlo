"""Podstawy prawne roku obrotowego: ustawa o rachunkowości, CIT i Ordynacja podatkowa."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

ROK = Podstawa("DU/1994/591", "art. 3 ust. 1 pkt 9")
ROK_CIT = Podstawa("DU/1992/86", "art. 8 ust. 3")
# Łączenie roku z następnym: ust. 2 daje zasadę, ust. 2a dopuszcza ją przy starcie w drugiej połowie roku.
ROK_LACZONY = (Podstawa("DU/1992/86", "art. 8 ust. 2"), Podstawa("DU/1992/86", "art. 8 ust. 2a"))
ROK_KALENDARZOWY = Podstawa("DU/1997/926", "art. 11")
ROK_LIKWIDACJI = Podstawa("DU/1992/86", "art. 8 ust. 6")
