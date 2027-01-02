"""Operacje modułu PIT: składa je z plików tematycznych, a spis rejestru czyta operacje tylko stąd."""

from __future__ import annotations

from eliczydlo.moduly.pit.operacje_forma import OPERACJE_FORMY
from eliczydlo.moduly.pit.operacje_informacje import OPERACJE_INFORMACJE
from eliczydlo.moduly.pit.operacje_inwestycje import OPERACJE_INWESTYCJI
from eliczydlo.moduly.pit.operacje_inwestycje_utrata import OPERACJE_INWESTYCJI_UTRATY
from eliczydlo.moduly.pit.operacje_kasowa import OPERACJE_KASOWEJ
from eliczydlo.moduly.pit.operacje_koszt import OPERACJE_KOSZTU
from eliczydlo.moduly.pit.operacje_kwartalne import OPERACJE_KWARTALNE
from eliczydlo.moduly.pit.operacje_kwoty_zeznania import OPERACJE_KWOTY_ZEZNANIA
from eliczydlo.moduly.pit.operacje_odliczenia import OPERACJE_ODLICZEN
from eliczydlo.moduly.pit.operacje_wydatki import OPERACJE_WIERZYTELNOSCI, OPERACJE_WYDATKI
from eliczydlo.moduly.pit.operacje_uproszczone import OPERACJE_UPROSZCZONE
from eliczydlo.moduly.pit.operacje_termin import OPERACJE_TERMIN
from eliczydlo.moduly.pit.operacje_ulgi import OPERACJE_ULGI
from eliczydlo.moduly.pit.operacje_rozliczenie_ulg import OPERACJE_ROZLICZENIA_ULG
from eliczydlo.moduly.pit.operacje_ulgi_firmy import OPERACJE_HISTORII_ULG, OPERACJE_LISTY_ZGLOSZEN, OPERACJE_ZGLOSZEN_ULG
from eliczydlo.moduly.pit.operacje_zagranica_opp import OPERACJE_ZAGRANICA_OPP
from eliczydlo.moduly.pit.operacje_zeznanie import OPERACJE_ZEZNANIA_WYBOROW
from eliczydlo.moduly.pit.operacje_zwolnienie import OPERACJE_ZWOLNIENIA

OPERACJE = (
    *OPERACJE_WYDATKI,
    *OPERACJE_WIERZYTELNOSCI,
    *OPERACJE_INFORMACJE,
    *OPERACJE_KOSZTU,
    *OPERACJE_INWESTYCJI,
    *OPERACJE_INWESTYCJI_UTRATY,
    *OPERACJE_KASOWEJ,
    *OPERACJE_ZAGRANICA_OPP,
    *OPERACJE_TERMIN,
    *OPERACJE_UPROSZCZONE,
    *OPERACJE_FORMY,
    *OPERACJE_KWOTY_ZEZNANIA,
    *OPERACJE_KWARTALNE,
    *OPERACJE_ODLICZEN,
    *OPERACJE_ULGI,
    *OPERACJE_ZGLOSZEN_ULG,
    *OPERACJE_LISTY_ZGLOSZEN,
    *OPERACJE_HISTORII_ULG,
    *OPERACJE_ROZLICZENIA_ULG,
    *OPERACJE_ZEZNANIA_WYBOROW,
    *OPERACJE_ZWOLNIENIA,
)
