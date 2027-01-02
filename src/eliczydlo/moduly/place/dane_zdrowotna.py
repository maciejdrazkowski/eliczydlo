"""Dane składki zdrowotnej pracownika, zleceniobiorcy i osoby powołanej: przychód, składki i zaliczka z 2021 r."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum, auto


class RodzajZaliczki(Enum):
    # Stosunek pracy: zaliczka według progu i kwoty zmniejszającej z PIT.
    ART_32 = auto()
    # Zlecenie i dzieło: zaliczka jedną stawką, bez progu.
    ART_41 = auto()


class BezObnizenia(Enum):
    # Płatnik osoby powołanej nie obniża składki do zaliczki.
    POWOLANIE = auto()
    # Zryczałtowany podatek od tego przychodu zamiast zaliczki: składka bez obniżenia.
    RYCZALT = auto()
    # Przychód zwolniony na mocy umowy międzynarodowej: składka bez obniżenia.
    UMOWA_MIEDZYNARODOWA = auto()
    # Wniosek o nieobliczanie zaliczki: składka bez obniżenia.
    WNIOSEK_ART_32_UST_6 = auto()
    # Przychód wolny od podatku bez zaliczki: składka wynosi zero.
    INNE_ZWOLNIENIE = auto()


@dataclass(frozen=True, slots=True)
class Zaliczka2021:
    rodzaj: RodzajZaliczki
    # Przychód do zaliczki u tego płatnika, liczony tak, jakby nie był zwolniony.
    przychod: Decimal
    koszty: Decimal
    # Składki społeczne odliczane od dochodu.
    skladki: Decimal
    # Dochód z wcześniejszych list roku; przy zleceniu i dziele zero.
    dochod_przed_miesiacem: Decimal
    # Oświadczenie PIT-2 u tego płatnika; brane pod uwagę tylko przy stosunku pracy.
    pit2: bool


@dataclass(frozen=True, slots=True)
class DaneSkladkiZdrowotnej:
    # Przychód z tytułu w miesiącu wypłaty, razem z listą liczoną teraz.
    przychod: Decimal
    # Składki E, R i C potrącone za ten miesiąc; przy powołaniu zero.
    skladki_ubezpieczonego: Decimal
    zaliczka: Zaliczka2021 | BezObnizenia
    # Składka zdrowotna z zatwierdzonych list tej osoby w tym miesiącu wypłaty.
    potracono_wczesniej: Decimal
