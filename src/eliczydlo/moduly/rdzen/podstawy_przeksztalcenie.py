"""Podstawy przekształcenia JDG w spółkę z o.o.: KSH o dniu przekształcenia i Ordynacja o prawach przechodzących na spółkę."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Dzień przekształcenia to dzień wpisu spółki do rejestru (tekst DU/2000/1037, art. 584(1)).
KSH_584_1 = Podstawa("DU/2000/1037", "art. 584(1)")
# Prawa przechodzą na jednoosobową spółkę, z wyjątkiem tych, których nie da się kontynuować w spółce (tekst DU/1997/926 z 21.04.2026, art. 93a § 4).
OP_93A_4 = Podstawa("DU/1997/926", "art. 93a § 4")
