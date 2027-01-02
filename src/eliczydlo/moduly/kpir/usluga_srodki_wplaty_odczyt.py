"""Odczyt wpłat na środek trwały. Niczego nie zapisuje."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.kpir.baza_srodki_wplaty import suma_wplat_w_kosztach
from eliczydlo.silnik.kontekst import Kontekst


def wplata_w_kosztach(k: Kontekst, srodek_id: int) -> Decimal:
    """Suma kosztów czynnych wpłat na ten składnik. Wpłata cofnięta się nie liczy, a bez wpłat wynik to 0."""
    return suma_wplat_w_kosztach(k.conn, srodek_id)
