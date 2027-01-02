"""Dane oprocentowania nadpłaty: źródło nadpłaty, daty z dokumentów i wynik polecenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, auto


class ZrodloNadplaty(Enum):
    # Każde źródło ma własny termin zwrotu i własne zasady oprocentowania (art. 76b, 77 i 78 Ordynacji).
    ZEZNANIE = auto()
    ZEZNANIE_ELEKTRONICZNE_PIT = auto()
    # Korekta złożona przed upływem terminu deklaracji (art. 77 § 2 pkt 1 i 3).
    KOREKTA_W_TERMINIE = auto()
    # Korekta bez decyzji (art. 77 § 1 pkt 6).
    KOREKTA_BEZ_DECYZJI = auto()
    # Decyzja stwierdzająca nadpłatę (art. 77 § 1 pkt 2).
    STWIERDZENIE = auto()
    # Decyzja o zmianie, uchyleniu albo stwierdzeniu nieważności (art. 77 § 1 pkt 1 i 3).
    UCHYLENIE_DECYZJI = auto()
    # Orzeczenie Trybunału Konstytucyjnego albo Trybunału Sprawiedliwości UE (art. 77 § 1 pkt 4 i 4a).
    ORZECZENIE_TK_TSUE = auto()
    # Zastosowanie się do interpretacji, która potem została zmieniona (art. 77 § 1 pkt 2 i 6).
    INTERPRETACJA = auto()
    ZWROT_PODATKU = auto()
    # Zwrot VAT ma własne zasady w ustawie o VAT, więc program go nie liczy.
    ZWROT_VAT = auto()


@dataclass(frozen=True, slots=True)
class DaneOprocentowania:
    zrodlo: ZrodloNadplaty
    kwota: Decimal
    # Dzień powstania nadpłaty (art. 73).
    powstanie: date
    # Wniosek, korekta albo deklaracja ze zwrotem.
    wniosek: date | None
    # Przy korekcie liczy się też termin od zeznania, bo zwrot nie może przypaść wcześniej.
    podatek_dochodowy: bool
    # Dzień złożenia zeznania, wymagany przy zeznaniu i korekcie podatku dochodowego.
    zeznanie: date | None
    # Zeznanie, a przy korekcie w terminie korekta, złożone elektronicznie w PIT.
    zeznanie_elektroniczne_pit: bool
    # Decyzja stwierdzająca nadpłatę. None oznacza, że nie wydano.
    decyzja: date | None
    # Decyzja o zmianie albo uchyleniu, od której liczy się oprocentowanie.
    uchylenie: date | None
    # Nowa decyzja albo decyzja uchylająca, a gdy nowej nie trzeba, doręczenie odpisu wyroku.
    poczatek_terminu: date | None
    # Wejście w życie orzeczenia TK albo publikacja sentencji TSUE.
    publikacja_orzeczenia: date | None
    # Dzień zwrotu albo zaliczenia. None oznacza, że program podaje tylko termin.
    zwrot: date | None
    opoznil_podatnik: bool
    przyczynil_sie_organ: bool
