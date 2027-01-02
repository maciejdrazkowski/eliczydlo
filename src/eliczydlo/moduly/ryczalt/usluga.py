"""Usługi modułu ryczałt. Funkcje publiczne są z plików `usluga_<temat>.py`, a kody odmów składa się tutaj."""

from __future__ import annotations

from eliczydlo.moduly.ryczalt.usluga_poprawki import (
    KODY_ODMOW_POPRAWKI,
    podglad_popraw,
    podglad_zmniejsz,
    popraw_przychod,
    popraw_przychod_w_transakcji,
    uzupelnij_nabywce,
    wpisy_dowodu,
    zmniejsz_przychod,
    zmniejsz_przychod_w_transakcji,
)
from eliczydlo.moduly.ryczalt.usluga_zagranica import KODY_ODMOW as KODY_ODMOW_ZAGRANICY
from eliczydlo.moduly.ryczalt.usluga_zapis import (
    KODY_ODMOW_ZAPISU,
    dodaj_przychod,
    dodaj_przychod_w_transakcji,
    ewidencja_dzis,
)

__all__ = [
    "KODY_ODMOW",
    "dodaj_przychod",
    "dodaj_przychod_w_transakcji",
    "ewidencja_dzis",
    "podglad_popraw",
    "podglad_zmniejsz",
    "popraw_przychod",
    "popraw_przychod_w_transakcji",
    "uzupelnij_nabywce",
    "wpisy_dowodu",
    "zmniejsz_przychod",
    "zmniejsz_przychod_w_transakcji",
]

KODY_ODMOW: tuple[str, ...] = (*KODY_ODMOW_ZAPISU, *KODY_ODMOW_POPRAWKI, *KODY_ODMOW_ZAGRANICY)
