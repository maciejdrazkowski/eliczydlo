"""Usługi modułu ryczałt. Funkcje publiczne są z plików `usluga_<temat>.py`, a kody odmów składa się tutaj."""

from __future__ import annotations

from eliczydlo.moduly.ryczalt.usluga_zapis import KODY_ODMOW_ZAPISU, dodaj_przychod, dodaj_przychod_w_transakcji

__all__ = ["KODY_ODMOW", "dodaj_przychod", "dodaj_przychod_w_transakcji"]

KODY_ODMOW: tuple[str, ...] = KODY_ODMOW_ZAPISU
