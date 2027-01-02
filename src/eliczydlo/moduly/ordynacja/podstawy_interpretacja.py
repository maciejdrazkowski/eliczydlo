"""Podstawy prawne interpretacji indywidualnej: stałe cytowane w regułach i usłudze. Bez liczenia."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Ordynacja podatkowa (DU/1997/926) art. 14d § 1: trzy miesiące od otrzymania wniosku.
OP_14D_1 = Podstawa("DU/1997/926", "art. 14d § 1")

# Art. 14f § 1: opłata 40 zł w terminie 7 dni; § 2: opłata od każdego odrębnego stanu faktycznego.
OP_14F_1 = Podstawa("DU/1997/926", "art. 14f § 1")
OP_14F_2 = Podstawa("DU/1997/926", "art. 14f § 2")

# Art. 14m § 2: okres ochrony po zmianie interpretacji, do końca roku, kwartału albo miesiąca.
OP_14M_2 = Podstawa("DU/1997/926", "art. 14m § 2")

# Art. 14o § 1: brak wydania w terminie to interpretacja stwierdzająca prawidłowość stanowiska.
OP_14O_1 = Podstawa("DU/1997/926", "art. 14o § 1")

# Art. 139 § 4: terminy i okresy wyłączone z biegu terminu załatwienia sprawy.
OP_139_4 = Podstawa("DU/1997/926", "art. 139 § 4")
