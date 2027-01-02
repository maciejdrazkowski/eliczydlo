"""Operacje KPiR. Składa je z części tematycznych, żeby spis znał jeden zbiór `OPERACJE` na moduł."""

from __future__ import annotations

from eliczydlo.moduly.kpir.operacje_obowiazek import OPERACJE as OPERACJE_OBOWIAZKU
from eliczydlo.moduly.kpir.operacje_wpis import OPERACJE as OPERACJE_WPISU

OPERACJE = (*OPERACJE_OBOWIAZKU, *OPERACJE_WPISU)
