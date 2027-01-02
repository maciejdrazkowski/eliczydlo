"""Podstawy kosztu rat, których nie ma we wspólnych podstawach ordynacji."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Art. 67a § 1 pkt 1: organ może odroczyć albo rozłożyć na raty zapłatę podatku.
OP_67A_1_PKT_1 = Podstawa("DU/1997/926", "art. 67a § 1 pkt 1")

# Art. 67a § 1 pkt 2: to samo dla zaległości podatkowej wraz z odsetkami za zwłokę.
OP_67A_1_PKT_2 = Podstawa("DU/1997/926", "art. 67a § 1 pkt 2")
