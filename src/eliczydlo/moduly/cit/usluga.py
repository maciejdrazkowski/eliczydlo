"""Usługi modułu cit: kody odmów z tematów i eksport usług uproszczeń cen transferowych."""

from __future__ import annotations

from eliczydlo.moduly.cit.usluga_pozyczki import KODY_ODMOW as KODY_ODMOW_POZYCZKI
from eliczydlo.moduly.cit.usluga_uproszczenia_tp import pozyczka_uproszczona, uslugi_niskiej_wartosci

KODY_ODMOW: tuple[str, ...] = (*KODY_ODMOW_POZYCZKI,)

__all__ = ["KODY_ODMOW", "pozyczka_uproszczona", "uslugi_niskiej_wartosci"]
