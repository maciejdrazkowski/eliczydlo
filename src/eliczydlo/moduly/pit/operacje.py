"""Operacje modułu PIT: składa je z plików tematycznych, a spis rejestru czyta operacje tylko stąd."""

from __future__ import annotations

from eliczydlo.moduly.pit.operacje_informacje import OPERACJE_INFORMACJE
from eliczydlo.moduly.pit.operacje_koszt import OPERACJE_KOSZTU
from eliczydlo.moduly.pit.operacje_wydatki import OPERACJE_WYDATKI

OPERACJE = (*OPERACJE_WYDATKI, *OPERACJE_INFORMACJE, *OPERACJE_KOSZTU)
