"""Podstawy prawne interpretacji indywidualnej: stałe cytowane w regułach i usłudze. Bez liczenia."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Trzy miesiące od otrzymania wniosku.
OP_14D_1 = Podstawa("DU/1997/926", "art. 14d § 1")

# Opłata 40 zł w terminie 7 dni; opłata od każdego odrębnego stanu faktycznego.
OP_14F_1 = Podstawa("DU/1997/926", "art. 14f § 1")
OP_14F_2 = Podstawa("DU/1997/926", "art. 14f § 2")

# Art. 14m § 2: okres ochrony po zmianie interpretacji, do końca roku, kwartału albo miesiąca.
OP_14M_2 = Podstawa("DU/1997/926", "art. 14m § 2")

# Brak wydania w terminie to interpretacja stwierdzająca prawidłowość stanowiska.
OP_14O_1 = Podstawa("DU/1997/926", "art. 14o § 1")

# Terminy i okresy wyłączone z biegu terminu załatwienia sprawy.
OP_139_4 = Podstawa("DU/1997/926", "art. 139 § 4")
