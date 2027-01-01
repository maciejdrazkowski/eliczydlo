"""Operacje modułu vat: składa `OPERACJE` z plików tematycznych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from eliczydlo.moduly.vat import operacje_przeliczenie, operacje_proporcja, operacje_wpis, operacje_zwolnienie

OPERACJE = (
    *operacje_zwolnienie.OPERACJE,
    *operacje_wpis.OPERACJE,
    *operacje_przeliczenie.OPERACJE,
    *operacje_proporcja.OPERACJE,
)
