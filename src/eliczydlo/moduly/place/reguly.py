"""Zbiorcze reguły modułu place: kody odmów, które spis programu zbiera z pozostałych kroków."""

from __future__ import annotations

KODY_ODMOW: tuple[str, ...] = (
    "place.orzeczenie_otwarte",
    "place.status_naklada_sie",
    "place.status_wycofany",
    "place.powod_pusty",
    "place.stopa_poza_zakresem",
    "place.stopa_bez_konca",
    "place.stopa_pozniejsza",
)
