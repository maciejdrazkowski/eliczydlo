"""Pełne składki roku dla doradcy: składki społeczne i FP oraz FS za każdy miesiąc, bez bazy i bez zapisu."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.zus.dane_fundusze import DaneFunduszy, PelnySkladkiRoku
from eliczydlo.moduly.zus.dane_spoleczne import DanePodstawy, DaneSkladek, DaneStopyWypadkowej, RodzajPodstawy
from eliczydlo.moduly.zus.dane_tytul import RodzajTytulu
from eliczydlo.moduly.zus.reguly_fundusze import WYBOR_FUNDUSZE_WLASCICIELA
from eliczydlo.moduly.zus.reguly_spoleczne import WYBOR_SKLADKI_MIESIACA
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def pelny_zus_od_danych(k: Kontekst, rok: int, *, z_chorobowym: bool) -> PelnySkladkiRoku:
    spoleczne = Decimal(0)
    fundusz_pracy = Decimal(0)
    # Podstawy narastają od stycznia, tak samo jak w rozliczeniu, więc limit roczny działa tak samo.
    narastanie = Decimal(0)
    obliczenia: list[Obliczenie] = []
    for miesiac in Okres.rok(rok).miesiace():
        dni = (miesiac.do - miesiac.od).days + 1
        skladki = policz(
            WYBOR_SKLADKI_MIESIACA,
            DaneSkladek(
                tytul=RodzajTytulu.DZIALALNOSC,
                podstawa=DanePodstawy(RodzajPodstawy.PELNA, miesiac, dni, 0, None, None, False),
                er=True,
                chorobowe=z_chorobowym,
                wypadkowe=True,
                stopa_wypadkowa=DaneStopyWypadkowej(1, None),
                podstawy_er_od_poczatku_roku=narastanie,
            ),
            cechy=k.firma.na_dzien(miesiac.do),
            na_dzien=miesiac.do,
            przepisy=k.przepisy,
        )
        fundusze = policz(
            WYBOR_FUNDUSZE_WLASCICIELA,
            DaneFunduszy(
                podstawa_er=skladki.kwota("podstawa_er").wartosc,
                inne_podstawy=Decimal(0),
                dni_podstawy=dni,
                miesiac=miesiac,
                er_obowiazkowe=True,
                zwolniony=False,
                wiek=None,
            ),
            cechy=k.firma.na_dzien(miesiac.do),
            na_dzien=miesiac.do,
            przepisy=k.przepisy,
        )
        narastanie += skladki.kwota("podstawa_er_do_limitu").wartosc
        spoleczne += skladki.kwota("razem").wartosc
        fundusz_pracy += fundusze.kwota("fp_fs").wartosc
        obliczenia.extend((skladki, fundusze))
    return PelnySkladkiRoku(spoleczne=spoleczne, fundusz_pracy=fundusz_pracy, obliczenia=tuple(obliczenia))
