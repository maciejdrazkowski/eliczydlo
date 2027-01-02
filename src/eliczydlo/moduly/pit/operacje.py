"""Operacje modułu PIT: składa je z plików tematycznych, a spis rejestru czyta operacje tylko stąd."""

from __future__ import annotations

from eliczydlo.moduly.pit.operacje_informacje import OPERACJE_INFORMACJE
from eliczydlo.moduly.pit.operacje_inwestycje import OPERACJE_INWESTYCJI
from eliczydlo.moduly.pit.operacje_koszt import OPERACJE_KOSZTU
from eliczydlo.moduly.pit.operacje_wydatki import OPERACJE_WYDATKI
from eliczydlo.moduly.pit.operacje_uproszczone import OPERACJE_UPROSZCZONE
from eliczydlo.moduly.pit.operacje_zagranica_opp import OPERACJE_ZAGRANICA_OPP

OPERACJE = (
    *OPERACJE_WYDATKI,
    *OPERACJE_INFORMACJE,
    *OPERACJE_KOSZTU,
    *OPERACJE_INWESTYCJI,
    *OPERACJE_ZAGRANICA_OPP,
    *OPERACJE_UPROSZCZONE,
)
