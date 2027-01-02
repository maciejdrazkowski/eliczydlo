"""Zobowiązania rdzenia: sklejenie części, które dopisują kroki z terminem.

Krok rdzenia z terminem dopisuje do `CZESCI_ZOBOWIAZAN` swoją funkcję `zobowiazania_<temat>`. Żadna część
nie jest tu obliczana, bo każda należy do kroku, który zna swój termin i kwotę.
"""

from __future__ import annotations

from collections.abc import Callable

from eliczydlo.moduly.rdzen import (
    usluga_niewyplacalnosc,
    usluga_obowiazki,
    usluga_odpady,
    usluga_podatek_lokalny,
    usluga_rejestr,
    usluga_stawki_lokalne,
    usluga_zawiazanie,
)
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.zobowiazanie import Zobowiazanie

CZESCI_ZOBOWIAZAN: tuple[Callable[[Kontekst, Okres], tuple[Zobowiazanie, ...]], ...] = (
    usluga_odpady.zobowiazania_bdo,
    usluga_niewyplacalnosc.zobowiazania_niewyplacalnosc,
    usluga_obowiazki.zobowiazania_srodowisko,
    usluga_zawiazanie.zobowiazania_zawiazanie,
    usluga_rejestr.zobowiazania_rejestru,
    usluga_podatek_lokalny.zobowiazania_raty_lokalne,
    usluga_stawki_lokalne.zobowiazania_lokalne_roczne,
)


def zobowiazania(k: Kontekst, okres: Okres) -> tuple[Zobowiazanie, ...]:
    return tuple(zobowiazanie for czesc in CZESCI_ZOBOWIAZAN for zobowiazanie in czesc(k, okres))
