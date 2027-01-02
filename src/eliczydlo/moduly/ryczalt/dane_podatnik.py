"""Przychody podatnika ryczałtu: pytanie o okres i części przychodu po zmniejszeniach, udziale i stawce.

Kwoty są w złotych w `Decimal`. Część ma już stawkę i udział wspólnika, więc wywołujący ich nie mnoży drugi raz.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_ewidencja import RodzajWpisu
from eliczydlo.moduly.ryczalt.dane_zmniejszenia import ResztaZmniejszenia
from eliczydlo.silnik.okres import Okres


@dataclass(frozen=True, slots=True)
class PytaniePrzychodu:
    # Jeden miesiąc albo ciąg pełnych miesięcy jednego roku, najwcześniej od stycznia 2025 r.
    okres: Okres
    # `None` dla właściciela JDG, w spółce cywilnej wymagany. Wskazuje osobę, a nie jedno okno udziału.
    wspolnik_id: str | None


@dataclass(frozen=True, slots=True)
class CzescWpisu:
    wpis_id: int
    data_uzyskania: date
    rodzaj: RodzajWpisu
    punkt: Punkt
    zrodlo: ZrodloPrzychodu
    stawka: Decimal
    # Po zmniejszeniach i po udziale, większy od zera, także z ułamkiem grosza.
    przychod: Decimal


@dataclass(frozen=True, slots=True)
class CzescPrzychodu:
    punkt: Punkt
    zrodlo: ZrodloPrzychodu
    stawka: Decimal
    przychod: Decimal
    # Część `przychod` z wpisów zbycia, po tych samych zmniejszeniach.
    w_tym_zbycie: Decimal
    # Część `przychod` z dni zawieszenia działalności. `None`, gdy zawieszenie jest, a metoda kasowa go nie wyklucza:
    # ewidencja nie odróżnia wtedy przychodu kasowego należnego za dni sprzed zawieszenia.
    w_tym_zawieszenie: Decimal | None


@dataclass(frozen=True, slots=True)
class PrzychodyPodatnika:
    czesci: tuple[CzescPrzychodu, ...]
    # Kwoty całej ewidencji, przed udziałem. Wywołujący ich nie odejmuje.
    do_przeniesienia: Decimal
    reszty: tuple[ResztaZmniejszenia, ...]
    uwagi: tuple[str, ...]
