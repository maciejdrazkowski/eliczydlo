"""Wybory i kody odmów modułu vat. Każdy temat ma własny plik `reguly_<temat>.py`, a ten plik tylko je składa."""

from __future__ import annotations

from eliczydlo.moduly.vat import (
    reguly_moment,
    reguly_odliczenie,
    reguly_oznaczenia,
    reguly_przeliczenie,
    reguly_proporcja,
    reguly_zwolnienie,
)

WYBORY = (
    *reguly_zwolnienie.WYBORY,
    *reguly_moment.WYBORY,
    *reguly_odliczenie.WYBORY,
    *reguly_oznaczenia.WYBORY,
    *reguly_przeliczenie.WYBORY,
    *reguly_proporcja.WYBORY,
)
KODY_ODMOW: tuple[str, ...] = (
    *reguly_zwolnienie.KODY_ODMOW,
    *reguly_moment.KODY_ODMOW,
    *reguly_oznaczenia.KODY_ODMOW,
    *reguly_przeliczenie.KODY_ODMOW,
    *reguly_proporcja.KODY_ODMOW,
)
