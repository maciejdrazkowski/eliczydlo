"""Oznaczenia wpisu VAT w usłudze: liczy je na ostatni dzień miesiąca i zamienia wynik na pola wpisu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.vat.dane_oznaczenia import BFK, BRAK, DI, IMP, MK, OFF, DaneOznaczen, KodyWpisu
from eliczydlo.moduly.vat.reguly_oznaczenia import WYBOR_OZNACZENIA
from eliczydlo.moduly.vat.usluga_cechy import cechy_czynnej
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def oznaczenia(k: Kontekst, okres: Okres, d: DaneOznaczen) -> Obliczenie:
    # Wersja tabel i przepisów zależy od dnia, więc liczymy na ostatni dzień miesiąca ewidencji.
    return policz(WYBOR_OZNACZENIA, d, cechy=cechy_czynnej(k, okres), na_dzien=okres.do, przepisy=k.przepisy)


def kody_wpisu(o: Obliczenie) -> KodyWpisu:
    w = {ustalenie.klucz: ustalenie.wartosc for ustalenie in o.ustalenia}
    znacznik = w.get("znacznik")
    typ = _tekst(w, "typ")
    kody: list[str] = []
    # Znaczniki OFF i BFK idą do osobnych pól, numer KSeF nie jest oznaczeniem, więc na liście zostaje DI.
    if znacznik == DI:
        kody.append(DI)
    if _flaga(w, "mk"):
        kody.append(MK)
    if _flaga(w, "imp"):
        kody.append(IMP)
    # Kody GTU z reguły idą na wpis razem z oznaczeniami, bo z nich buduje się GTU w JPK.
    gtu = w.get("gtu")
    if isinstance(gtu, str) and gtu:
        kody.extend(gtu.split(","))
    return KodyWpisu(
        off=znacznik == OFF,
        bfk=znacznik == BFK,
        typ_dokumentu=None if typ == BRAK else typ,
        tp=_flaga(w, "tp"),
        oznaczenia=tuple(kody),
    )


def _tekst(w: dict[str, date | bool | str], klucz: str) -> str:
    wartosc = w.get(klucz)
    if not isinstance(wartosc, str):
        raise ValueError(f"Ślad oznaczeń nie ma napisu {klucz}.")
    return wartosc


def _flaga(w: dict[str, date | bool | str], klucz: str) -> bool:
    wartosc = w.get(klucz)
    if not isinstance(wartosc, bool):
        raise ValueError(f"Ślad oznaczeń nie ma wartości logicznej {klucz}.")
    return wartosc
