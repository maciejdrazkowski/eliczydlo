"""Usługa uproszczeń cen transferowych: odczyt, czy usługa albo pożyczka spełnia warunki uproszczenia. Nic nie zapisuje."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.cit.dane_uproszczenia_tp import DanePozyczkiTp, DaneUslugNiskiejWartosci
from eliczydlo.moduly.cit.reguly_uproszczenia_tp import WYBOR_POZYCZKI, WYBOR_USLUGI
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor


def _licz[D](k: Kontekst, wybor: Wybor[D], dane: D, na_dzien: date) -> Obliczenie:
    return policz(wybor, dane, cechy=k.firma.na_dzien(na_dzien), na_dzien=na_dzien, przepisy=k.przepisy)


def uslugi_niskiej_wartosci(k: Kontekst, polecenie: DaneUslugNiskiejWartosci) -> Obliczenie:
    return _licz(k, WYBOR_USLUGI, polecenie, date(polecenie.rok, 12, 31))


def pozyczka_uproszczona(k: Kontekst, polecenie: DanePozyczkiTp) -> Obliczenie:
    return _licz(k, WYBOR_POZYCZKI, polecenie, date(polecenie.poczatek_roku.year, 12, 31))
