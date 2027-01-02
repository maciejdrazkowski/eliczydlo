"""Podstawy końca działalności: przepisy PIT o sprzedaży składników majątku po likwidacji."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Lit. a dotyczy przedsiębiorcy prowadzącego działalność, lit. b wspólnika spółki cywilnej.
PIT_14_2_17_A = Podstawa("DU/1991/350", "art. 14 ust. 2 pkt 17 lit. a")
PIT_14_2_17_B = Podstawa("DU/1991/350", "art. 14 ust. 2 pkt 17 lit. b")
PIT_14_3_12_A = Podstawa("DU/1991/350", "art. 14 ust. 3 pkt 12 lit. a")
PIT_14_3_12_B = Podstawa("DU/1991/350", "art. 14 ust. 3 pkt 12 lit. b")
# Termin w latach kończy się w ostatnim roku, który odpowiada początkowemu dniowi terminu.
ORD_12_4 = Podstawa("DU/1997/926", "art. 12 § 4")
