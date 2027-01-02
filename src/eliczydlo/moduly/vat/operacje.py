"""Operacje modułu vat: składa `OPERACJE` z plików tematycznych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from eliczydlo.moduly.vat import (
    operacje_import,
    operacje_kurs,
    operacje_pojazd,
    operacje_przelew,
    operacje_przeliczenie,
    operacje_proporcja,
    operacje_wpis,
    operacje_zwolnienie,
)

OPERACJE = (
    *operacje_zwolnienie.OPERACJE,
    *operacje_wpis.OPERACJE,
    *operacje_przelew.OPERACJE,
    *operacje_przeliczenie.OPERACJE,
    *operacje_proporcja.OPERACJE,
    *operacje_import.OPERACJE,
    *operacje_kurs.OPERACJE,
    *operacje_pojazd.OPERACJE,
)
