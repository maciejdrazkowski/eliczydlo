"""Operacje modułu zus: składa `OPERACJE` z plików tematycznych. Żadnych reguł, SQL ani sieci."""

from __future__ import annotations

from eliczydlo.moduly.zus import (
    operacje_korekta,
    operacje_krus_iwa,
    operacje_naleznosci,
    operacje_przerwy,
    operacje_tytul,
    operacje_zdrowotna,
    operacje_zgloszenia,
)

OPERACJE = (
    *operacje_korekta.OPERACJE,
    *operacje_krus_iwa.OPERACJE,
    *operacje_naleznosci.OPERACJE,
    *operacje_przerwy.OPERACJE,
    *operacje_tytul.OPERACJE,
    *operacje_zdrowotna.OPERACJE,
    *operacje_zgloszenia.OPERACJE,
)
