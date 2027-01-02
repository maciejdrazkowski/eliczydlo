"""Operacje modułu vat: składa `OPERACJE` z plików tematycznych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from eliczydlo.moduly.vat import (
    operacje_import,
    operacje_kasowa,
    operacje_korekta_roczna,
    operacje_kurs,
    operacje_limit,
    operacje_metoda,
    operacje_okres,
    operacje_oss_kwoty,
    operacje_pojazd,
    operacje_procedury,
    operacje_przekazanie,
    operacje_przelew,
    operacje_przeliczenie,
    operacje_proporcja,
    operacje_rejestracja,
    operacje_sme,
    operacje_stan_ue,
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
    *operacje_kasowa.OPERACJE,
    *operacje_korekta_roczna.OPERACJE,
    *operacje_kurs.OPERACJE,
    *operacje_pojazd.OPERACJE,
    *operacje_przekazanie.OPERACJE,
    *operacje_stan_ue.OPERACJE,
    *operacje_rejestracja.OPERACJE,
    *operacje_limit.OPERACJE,
    *operacje_metoda.OPERACJE,
    *operacje_okres.OPERACJE,
    *operacje_oss_kwoty.OPERACJE,
    *operacje_sme.OPERACJE,
    *operacje_procedury.OPERACJE,
)
