"""Dane funduszy wypłaty: podstawa, próg miesięczny, wiek, zwolnienia i składki już policzone w miesiącu."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from eliczydlo.moduly.place.dane import Plec
from eliczydlo.moduly.place.dane_umowa import ZwolnienieFp


@dataclass(frozen=True, slots=True)
class DaneFunduszy:
    podstawa: Decimal  # podstawa emerytalna i rentowa wypłaty bez limitu 30-krotności
    obowiazkowe_er: bool  # bez obowiązkowych emerytalnego i rentowego nie ma funduszy
    zatrudnia_pracownika: bool  # co najmniej jedna umowa o pracę w firmie w miesiącu wypłaty
    stawka_miesieczna: bool  # umowa o pracę albo zlecenie ze stawką miesięczną
    dni_tytulu: int | None  # None, gdy pełny miesiąc albo wypłata po ustaniu umowy
    dni_miesiaca: int
    podstawa_wczesniej: Decimal  # inne wypłaty miesiąca, niezwolnione czasowo, kwoty rzeczywiste
    do_progu_wczesniej: Decimal  # wszystkie inne wypłaty miesiąca, już w przeliczeniu na miesiąc
    podstawa_inni_platnicy: Decimal | None  # None, gdy osoba nie złożyła oświadczenia o innych płatnikach
    data_urodzenia: date
    plec: Plec
    zwolnienie: ZwolnienieFp | None
    zwolnienie_data: date | None
    fp_fs_wczesniej: Decimal
    fgsp_wczesniej: Decimal
