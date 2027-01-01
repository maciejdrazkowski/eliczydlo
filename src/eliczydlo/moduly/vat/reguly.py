"""Wybory i kody odmów modułu vat. Każdy temat ma własny plik `reguly_<temat>.py`, a ten plik tylko je składa."""

from __future__ import annotations

from eliczydlo.moduly.vat import reguly_zwolnienie

WYBORY = reguly_zwolnienie.WYBORY
KODY_ODMOW: tuple[str, ...] = reguly_zwolnienie.KODY_ODMOW
