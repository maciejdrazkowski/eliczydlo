"""Operacje KPiR. Składa je z części tematycznych, żeby spis znał jeden zbiór `OPERACJE` na moduł."""

from __future__ import annotations

from eliczydlo.moduly.kpir.operacje_dochod import OPERACJE as OPERACJE_DOCHODU
from eliczydlo.moduly.kpir.operacje_ksiega import OPERACJE as OPERACJE_KSIEGI
from eliczydlo.moduly.kpir.operacje_obowiazek import OPERACJE as OPERACJE_OBOWIAZKU
from eliczydlo.moduly.kpir.operacje_pojazd import OPERACJE as OPERACJE_POJAZDU
from eliczydlo.moduly.kpir.operacje_reczny import OPERACJE as OPERACJE_RECZNE
from eliczydlo.moduly.kpir.operacje_spis import OPERACJE as OPERACJE_SPISU
from eliczydlo.moduly.kpir.operacje_wpis import OPERACJE as OPERACJE_WPISU

OPERACJE = (
    *OPERACJE_OBOWIAZKU,
    *OPERACJE_WPISU,
    *OPERACJE_RECZNE,
    *OPERACJE_KSIEGI,
    *OPERACJE_POJAZDU,
    *OPERACJE_SPISU,
    *OPERACJE_DOCHODU,
)
