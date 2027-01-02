"""Stałe podstaw cytowane w regułach obowiązku i stawek podatków lokalnych: ustawa DU/1991/31 i Ordynacja DU/1997/926."""

from __future__ import annotations

from eliczydlo.silnik.podstawa import Podstawa

# Nieruchomości: budowle i granice stawek z art. 5.
PL_5_1_PKT_1 = Podstawa("DU/1991/31", "art. 5 ust. 1 pkt 1")
PL_5_1_PKT_2 = Podstawa("DU/1991/31", "art. 5 ust. 1 pkt 2")
PL_5_1_PKT_3 = Podstawa("DU/1991/31", "art. 5 ust. 1 pkt 3")

# Obowiązek i deklaracje od nieruchomości (art. 6) i od środków transportowych (art. 9).
PL_6_1 = Podstawa("DU/1991/31", "art. 6 ust. 1")
PL_6_2 = Podstawa("DU/1991/31", "art. 6 ust. 2")
PL_6_3 = Podstawa("DU/1991/31", "art. 6 ust. 3")
PL_6_4 = Podstawa("DU/1991/31", "art. 6 ust. 4")
PL_6_5 = Podstawa("DU/1991/31", "art. 6 ust. 5")
PL_6_11A = Podstawa("DU/1991/31", "art. 6 ust. 11a")
PL_6_9_PKT_1 = Podstawa("DU/1991/31", "art. 6 ust. 9 pkt 1")
PL_8_PKT_1 = Podstawa("DU/1991/31", "art. 8 pkt 1")
PL_8_PKT_2 = Podstawa("DU/1991/31", "art. 8 pkt 2")
PL_9_4 = Podstawa("DU/1991/31", "art. 9 ust. 4")
PL_9_5 = Podstawa("DU/1991/31", "art. 9 ust. 5")
PL_9_6_PKT_1 = Podstawa("DU/1991/31", "art. 9 ust. 6 pkt 1")

# Stawki transportowe i stawki ponad granicę: art. 10 ust. 1 i 3, art. 11 ust. 3 proporcja roku.
PL_10_1 = Podstawa("DU/1991/31", "art. 10 ust. 1")
PL_10_3 = Podstawa("DU/1991/31", "art. 10 ust. 3")
PL_11_3 = Podstawa("DU/1991/31", "art. 11 ust. 3")

# Opłata targowa: górna granica stawki dziennej z art. 19 pkt 1 lit. a.
PL_19_PKT_1_LIT_A = Podstawa("DU/1991/31", "art. 19 pkt 1 lit. a")

# Zaokrąglenie podstaw i kwot podatków do pełnych złotych (art. 63 § 1 Ordynacji).
OP_63_1 = Podstawa("DU/1997/926", "art. 63 § 1")
