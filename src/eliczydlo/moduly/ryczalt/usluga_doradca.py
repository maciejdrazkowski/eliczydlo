"""Funkcje dla doradcy: podatek od podanych kwot i limit przychodu ryczałtu na następny rok. Nic nie zapisuje.

Cechy bierze wołający, bo to jego założenie. Kurs i przychód z ewidencji czyta się tu, a liczy reguła.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.rdzen import usluga_kurs as rdzen_kurs
from eliczydlo.moduly.rdzen.dane_kurs import KursNbp
from eliczydlo.moduly.ryczalt.dane_doradca import DaneLimitu, DaneOdDanych
from eliczydlo.moduly.ryczalt.dane_odczyt import PokazEwidencje
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.reguly_doradca import LIMIT_NA_NASTEPNY_ROK, OD_DANYCH
from eliczydlo.moduly.ryczalt.usluga_odczyt import ewidencja
from eliczydlo.silnik.firma import Cechy, Ksiega
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie

KLUCZ_KURSU = "ryczalt.dzien_kursu_limitu"


def ryczalt_od_danych(k: Kontekst, d: DaneStawki, odliczenia: Decimal, *, cechy: Cechy, dzien: date) -> Obliczenie:
    return policz(
        OD_DANYCH,
        DaneOdDanych(stawka=d, odliczenia=odliczenia),
        cechy=cechy,
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def limit_ryczaltu(k: Kontekst, dzien: date) -> Obliczenie:
    okres = Okres(date(dzien.year, 1, 1), dzien)
    przychod = ewidencja(k, PokazEwidencje(okres)).suma
    # Limit obejmuje cały rok tylko wtedy, gdy każda część roku jest w ewidencji ryczałtu.
    tylko_ewidencja = all(
        okres_cech.cechy.ksiega is Ksiega.EWIDENCJA_RYCZALTU for okres_cech in k.firma.podziel(okres)
    )
    dzien_kursu = _dzien_kursu(k, dzien)
    kurs = _kurs_euro(k, dzien_kursu)
    return policz(
        LIMIT_NA_NASTEPNY_ROK,
        DaneLimitu(
            przychod=przychod,
            tylko_ewidencja=tylko_ewidencja,
            kurs=None if kurs is None else kurs.kurs,
            dzien_kursu=None if kurs is None else dzien_kursu,
        ),
        cechy=k.firma.na_dzien(dzien),
        na_dzien=dzien,
        przepisy=k.przepisy,
    )


def _dzien_kursu(k: Kontekst, dzien: date) -> date:
    # Od dnia, w którym kurs na następny rok jest znany, bierze się jego termin.
    # Wcześniej bierze się termin roku bieżącego.
    nastepny = k.przepisy.termin(KLUCZ_KURSU, date(dzien.year + 1, 1, 1)).dzien
    if dzien >= nastepny:
        return nastepny
    return k.przepisy.termin(KLUCZ_KURSU, date(dzien.year, 1, 1)).dzien


def _kurs_euro(k: Kontekst, dzien_kursu: date) -> KursNbp | None:
    try:
        return rdzen_kurs.kurs_nbp_dnia(k, "EUR", dzien_kursu)
    except Odmowa as blad:
        if blad.kod == "rdzen.brak_kursu":
            return None
        raise
