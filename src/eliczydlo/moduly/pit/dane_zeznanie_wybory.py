"""Wybory do zeznania rocznego PIT: rozliczenie, rachunek zwrotu, odpowiedzi do ulg, KRS i OPP, rezydencja i dzień złożenia."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.pit.dane_termin import Rezydencja
from eliczydlo.moduly.pit.dane_wspolne import DanePrawa
from eliczydlo.moduly.pit.dane_zagranica_opp import OdpowiedziAbolicji
from eliczydlo.moduly.pit.dane_zeznanie_skala import Rozliczenie


@dataclass(frozen=True, slots=True)
class RachunekZwrotu:
    iban: str
    # Zwrot idzie tylko na rachunek prywatny, bo rachunek firmowy należy do działalności.
    prywatny: bool
    # Kraj i SWIFT są potrzebne tylko przy rachunku zagranicznym, a przy polskim zostają puste.
    kraj: str | None
    swift: str | None
    waluta: str | None


@dataclass(frozen=True, slots=True)
class WyboryZeznania:
    rok: int
    wspolnik_id: str | None
    # Sposób rozliczenia dotyczy tylko skali, a przy podatku liniowym musi zostać pusty.
    rozliczenie: Rozliczenie | None
    # Odpowiedzi o małżeństwo i dzieci, od których zależy prawo do wybranego rozliczenia.
    prawo: DanePrawa | None
    abolicja: OdpowiedziAbolicji | None
    opp_krs: str | None
    opp_kwota: Decimal | None
    rachunek: RachunekZwrotu | None
    rezydencja: Rezydencja
    urzad_zagraniczny: str | None
    # Dzień złożenia zmienia podatek, bo zapłata liczy się do dnia złożenia zeznania.
    dzien_zeznania: date
