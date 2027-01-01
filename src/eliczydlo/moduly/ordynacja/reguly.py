"""Reguły ordynacji podatkowej: składa wybory z plików tematycznych."""

from __future__ import annotations

from eliczydlo.moduly.ordynacja.dane_naleznosci import DaneEgzekucji, DaneOdsetekStalych, DaneOdsetekUstawowych
from eliczydlo.moduly.ordynacja.dane_odsetki import DaneOdsetek
from eliczydlo.moduly.ordynacja.dane_sprawozdanie import DaneSprawozdania
from eliczydlo.moduly.ordynacja.reguly_naleznosci import KOSZTY_EGZEKUCJI, ODSETKI_STALE, ODSETKI_USTAWOWE
from eliczydlo.moduly.ordynacja.reguly_odsetki import ODSETKI
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import KODY_ODMOW as KODY_ODMOW_SPRAWOZDANIA
from eliczydlo.moduly.ordynacja.reguly_sprawozdanie import SPRAWOZDANIE
from eliczydlo.silnik.wybor import Wybor

WYBORY: tuple[
    Wybor[DaneOdsetekUstawowych]
    | Wybor[DaneOdsetekStalych]
    | Wybor[DaneEgzekucji]
    | Wybor[DaneOdsetek]
    | Wybor[DaneSprawozdania],
    ...,
] = (ODSETKI_USTAWOWE, ODSETKI_STALE, KOSZTY_EGZEKUCJI, ODSETKI, SPRAWOZDANIE)

KODY_ODMOW: tuple[str, ...] = KODY_ODMOW_SPRAWOZDANIA
