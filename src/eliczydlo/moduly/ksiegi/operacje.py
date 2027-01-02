"""Zbiorczy plik operacji modułu ksiąg. Spis czyta `OPERACJE` stąd, a kolejne kroki dopisują tu swoje tabele."""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.operacje_dekret import OPERACJE as OPERACJE_DEKRETU
from eliczydlo.moduly.ksiegi.operacje_konto import OPERACJE as OPERACJE_KONTA
from eliczydlo.moduly.ksiegi.operacje_okres import OPERACJE as OPERACJE_OKRESU
from eliczydlo.moduly.ksiegi.operacje_inwentaryzacja import OPERACJE as OPERACJE_INWENTARYZACJI
from eliczydlo.moduly.ksiegi.operacje_inwentaryzacja_zasady import OPERACJE as OPERACJE_INWENTARYZACJI_ZASAD
from eliczydlo.moduly.ksiegi.operacje_obowiazek import OPERACJE as OPERACJE_OBOWIAZKU
from eliczydlo.moduly.ksiegi.operacje_polityka import OPERACJE as OPERACJE_POLITYKI
from eliczydlo.moduly.ksiegi.operacje_pozycje import OPERACJE as OPERACJE_POZYCJI
from eliczydlo.moduly.ksiegi.operacje_rozliczenie import OPERACJE as OPERACJE_ROZLICZENIA
from eliczydlo.moduly.ksiegi.operacje_rozrachunki import OPERACJE as OPERACJE_ROZRACHUNKOW
from eliczydlo.moduly.ksiegi.operacje_uklad import OPERACJE as OPERACJE_UKLADU
from eliczydlo.moduly.ksiegi.operacje_waluty import OPERACJE as OPERACJE_WALUT
from eliczydlo.moduly.ksiegi.operacje_wydruk import OPERACJE as OPERACJE_WYDRUKU
from eliczydlo.moduly.ksiegi.operacje_zestawienie import OPERACJE as OPERACJE_ZESTAWIENIA

OPERACJE = (
    *OPERACJE_OKRESU,
    *OPERACJE_KONTA,
    *OPERACJE_POLITYKI,
    *OPERACJE_INWENTARYZACJI_ZASAD,
    *OPERACJE_INWENTARYZACJI,
    *OPERACJE_OBOWIAZKU,
    *OPERACJE_POZYCJI,
    *OPERACJE_DEKRETU,
    *OPERACJE_ROZLICZENIA,
    *OPERACJE_ROZRACHUNKOW,
    *OPERACJE_WALUT,
    *OPERACJE_ZESTAWIENIA,
    *OPERACJE_WYDRUKU,
    *OPERACJE_UKLADU,
)
