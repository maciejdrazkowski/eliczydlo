"""Ślad reguły likwidacji: ustalenie „likwidacja jest ogłoszona” powołuje się na art. 279 KSH.

Wartości i podstawa są przepisane z tekstu KSH (DU/2000/1037 t.j. 2024 poz. 18), a nie liczone funkcjami testowanymi.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_likwidacja import DaneLikwidacji, PrzyczynaRozwiazania
from eliczydlo.moduly.rdzen.reguly_likwidacja import LIKWIDACJA
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Podstawa

_ZOO = Cechy(
    forma=Forma.SPOLKA_ZOO,
    ksiega=Ksiega.KSIEGI_RACHUNKOWE,
    opodatkowanie=Opodatkowanie.CIT,
    vat=StatusVat.ZWOLNIONY,
)
_ART_279 = Podstawa("DU/2000/1037", "art. 279")


def _likwidacja(ogloszenie: date | None):
    dane = DaneLikwidacji(
        otwarcie=date(2027, 3, 1),
        przyczyna=PrzyczynaRozwiazania.UCHWALA_NOTARIALNA,
        umowa_z_wzorca=None,
        ogloszenie=ogloszenie,
        podzial=None,
        zobowiazania_splacone=None,
        likwidatorzy_sadowi=False,
    )
    return policz(LIKWIDACJA, dane, cechy=_ZOO, na_dzien=date(2027, 3, 1), przepisy=wczytaj())


def test_bez_ogloszenia_ustalenie_ogloszono_jest_falszem_z_art_279() -> None:
    ustalenie = _likwidacja(None).ustalenie("ogloszono")
    assert ustalenie.wartosc is False
    assert _ART_279 in ustalenie.przepisy


def test_z_ogloszeniem_ustalenie_ogloszono_jest_prawda_z_art_279() -> None:
    ustalenie = _likwidacja(date(2027, 3, 15)).ustalenie("ogloszono")
    assert ustalenie.wartosc is True
    assert _ART_279 in ustalenie.przepisy
