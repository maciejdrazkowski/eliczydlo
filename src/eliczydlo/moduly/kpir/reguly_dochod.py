"""Dochód roczny z księgi KPiR (N03-1-5): wzór z załącznika 1 rozporządzenia, dwa wiersze wyboru według roku.

Reguła dostaje już sumy roku z `usluga_dochod`. Liczy tylko wzór, bez SQL i bez odmów o danych.
Wzór jest ten sam w obu wierszach, różni się tylko podstawa, bo 2025 rok liczy się według rozporządzenia z 2019 r.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir.dane_dochod import DaneDochoduRocznego
from eliczydlo.moduly.kpir.podstawy import OBJ19_22, OBJ_22, PIT_24_2
from eliczydlo.moduly.kpir.reguly_wspolne import KPIR, wylaczenia
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.podstawa import Podstawa
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wiersz, Wybor

OD_DOCHODU_2025 = date(2025, 1, 9)
OD_DOCHODU_2026 = date(2026, 1, 1)


def _dochod(r: Rachunek, d: DaneDochoduRocznego, objasnienie: Podstawa) -> Obliczenie:
    zl = Jednostka.ZL
    przychod = r.dana("przychod", "Przychód roku", d.przychod, zl)
    spis_poczatkowy = r.dana("spis_poczatkowy", "Spis początkowy", d.spis_poczatkowy, zl)
    zakup = r.dana("zakup_towarow", "Zakup towarów i materiałów", d.zakup_towarow, zl)
    uboczne = r.dana("koszty_uboczne", "Koszty uboczne zakupu", d.koszty_uboczne, zl)
    spis_koncowy = r.dana("spis_koncowy", "Spis końcowy", d.spis_koncowy, zl)
    wydatki_pozostale = r.dana("razem_wydatki", "Pozostałe wydatki", d.razem_wydatki, zl)
    natura = r.dana("natura", "Część w naturze", d.natura, zl)
    towary = r.suma("towary", "Spis początkowy i zakupy", spis_poczatkowy, zakup, uboczne, przepisy=(objasnienie,))
    zuzyte = r.roznica("zuzyte", "Towary zużyte i sprzedane", towary, spis_koncowy, przepisy=(PIT_24_2, objasnienie))
    wydatki = r.suma("z_wydatkami", "Z pozostałymi wydatkami", zuzyte, wydatki_pozostale, przepisy=(objasnienie,))
    koszty = r.roznica("koszty_razem", "Koszty uzyskania przychodów", wydatki, natura, przepisy=(objasnienie,))
    dochod = r.roznica("dochod", "Dochód albo strata", przychod, koszty, przepisy=(PIT_24_2, objasnienie))
    return r.wynik(koszty, dochod)


def dochod_roczny_2025(r: Rachunek, d: DaneDochoduRocznego) -> Obliczenie:
    return _dochod(r, d, OBJ19_22)


def dochod_roczny(r: Rachunek, d: DaneDochoduRocznego) -> Obliczenie:
    return _dochod(r, d, OBJ_22)


WYBOR_DOCHODU_ROCZNEGO = Wybor[DaneDochoduRocznego](
    klucz="kpir.dochod_roczny",
    od=OD_DOCHODU_2025,
    wiersze=(
        Wiersz(gdy=KPIR, regula=dochod_roczny_2025, okno=Okno(OD_DOCHODU_2025, date(2025, 12, 31))),
        Wiersz(gdy=KPIR, regula=dochod_roczny, okno=Okno(OD_DOCHODU_2026, None)),
        *wylaczenia(OD_DOCHODU_2025),
    ),
)
