"""Wybory i kody odmów modułu vat. Każdy temat ma własny plik `reguly_<temat>.py`, a ten plik tylko je składa."""

from __future__ import annotations

from eliczydlo.moduly.vat import (
    reguly_import,
    reguly_kasowa,
    reguly_kurs,
    reguly_moment,
    reguly_obowiazek,
    reguly_odliczenie,
    reguly_oznaczenia,
    reguly_pojazd,
    reguly_przekazanie,
    reguly_przelew,
    reguly_przeliczenie,
    reguly_proporcja,
    reguly_rejestracja,
    reguly_stan_ue,
    reguly_zwolnienie,
)

WYBORY = (
    *reguly_zwolnienie.WYBORY,
    *reguly_moment.WYBORY,
    *reguly_odliczenie.WYBORY,
    *reguly_oznaczenia.WYBORY,
    *reguly_przeliczenie.WYBORY,
    *reguly_przelew.WYBORY,
    *reguly_proporcja.WYBORY,
    *reguly_rejestracja.WYBORY,
    *reguly_import.WYBORY,
    *reguly_kasowa.WYBORY,
    *reguly_kurs.WYBORY,
    *reguly_obowiazek.WYBORY,
    *reguly_pojazd.WYBORY,
    *reguly_przekazanie.WYBORY,
    *reguly_stan_ue.WYBORY,
)
KODY_ODMOW: tuple[str, ...] = (
    *reguly_zwolnienie.KODY_ODMOW,
    *reguly_moment.KODY_ODMOW,
    *reguly_oznaczenia.KODY_ODMOW,
    *reguly_przeliczenie.KODY_ODMOW,
    *reguly_przelew.KODY_ODMOW,
    *reguly_proporcja.KODY_ODMOW,
    *reguly_rejestracja.KODY_ODMOW,
    *reguly_import.KODY_ODMOW,
    *reguly_kasowa.KODY_ODMOW,
    *reguly_kurs.KODY_ODMOW,
    *reguly_obowiazek.KODY_ODMOW,
    *reguly_pojazd.KODY_ODMOW,
    *reguly_przekazanie.KODY_ODMOW,
    *reguly_stan_ue.KODY_ODMOW,
)
