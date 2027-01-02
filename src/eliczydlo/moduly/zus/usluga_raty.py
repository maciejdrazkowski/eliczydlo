"""Składka zdrowotna właściciela zapłacona ratami decyzji: suma wpłat rat za miesiąc, bez podziału na składki."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ordynacja.dane_decyzja import Zobowiazanie67a
from eliczydlo.moduly.ordynacja.usluga import zaplacono_ratami
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres


def zdrowotna_zaplacona_ratami(
    k: Kontekst,
    wspolnik_id: str | None,
    miesiac: Okres,
    osoba_id: int | None = None,
) -> Decimal:
    # Zapłata to część wpłat przypadająca na należność bez odsetek, bo odsetki nie są składką.
    return zaplacono_ratami(k, Zobowiazanie67a.SKLADKA_ZDROWOTNA, miesiac, wspolnik_id, osoba_id)
