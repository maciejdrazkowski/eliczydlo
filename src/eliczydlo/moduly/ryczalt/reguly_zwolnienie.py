"""Reguła zwolnienia przychodów ryczałtu: kwota zwolniona w okresie i jej podział na części.

Reguła nic nie zapisuje i nie czyta bazy. Dane wchodzą jako `DaneZwolnienia`, a przepisy czyta przez `Rachunek`.
Klucze kwot: `zwolnione` to kwota z okresu, `zwolnione.<kod>` to jej część,
`po_zwolnieniu.<kod>` to przychód części po zwolnieniu.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.ryczalt.dane import ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_zwolnienie import DaneZwolnienia
from eliczydlo.moduly.ryczalt.podstawy import PIT_21_44
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, PozycjaPodzialu, _podziel, formy_ryczaltu
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Korekta w dół nie cofa zwolnienia z okresu, więc ujemna różnica daje zero.
_POWOD_ZERA = "Zero, bo korekta w dół nie zmniejsza zwolnienia poza zero."


def zwolnienie_przychodu(r: Rachunek, d: DaneZwolnienia) -> Obliczenie:
    _sprawdz_wagi(d)
    zero = r.zero("zero", "Zero", _POWOD_ZERA, ())
    narastajaco = r.dana(
        "zwolnione_narastajaco", "Zwolnione od początku roku", d.zwolnione_narastajaco, Jednostka.ZL
    )
    wczesniej = r.dana("zwolnione_wczesniej", "Zwolnione przed okresem", d.zwolnione_wczesniej, Jednostka.ZL)
    roznica_okresu = r.roznica("roznica_okresu", "Zwolnione w okresie", narastajaco, wczesniej)
    kwota_okresu = r.wieksza("kwota_okresu", "Kwota zwolnienia w okresie", roznica_okresu, zero)
    wagi = tuple(
        r.dana(f"waga.{czesc.kod}", f"Waga części {czesc.kod}", waga, Jednostka.ZL)
        for czesc, waga in zip(d.czesci, d.wagi, strict=True)
    )
    suma_wag = r.suma("suma_wag", "Suma wag części", *wagi)
    zwolnione = r.mniejsza(
        "zwolnione", "Zwolnione w okresie", kwota_okresu, suma_wag, przepisy=(PIT_21_44,)
    )
    # Granica każdej części to jej waga, więc część nie dostaje więcej zwolnienia, niż mogła zwolnić.
    pozycje = tuple(PozycjaPodzialu(czesc.kod, waga, waga) for czesc, waga in zip(d.czesci, wagi, strict=True))
    przydzial = _podziel(r, "zwolnione", "Zwolnienie części", zwolnione, pozycje)
    po_zwolnieniu = tuple(
        r.roznica(
            f"po_zwolnieniu.{czesc.kod}",
            f"Przychód po zwolnieniu: {czesc.kod}",
            r.dana(f"przychod.{czesc.kod}", f"Przychód części {czesc.kod}", czesc.przychod, Jednostka.ZL),
            kwota,
        )
        for czesc, kwota in zip(d.czesci, przydzial, strict=True)
    )
    return r.wynik(zwolnione, *po_zwolnieniu)


def _sprawdz_wagi(d: DaneZwolnienia) -> None:
    if len(d.wagi) != len(d.czesci):
        raise ValueError("Wag zwolnienia ma być tyle, ile części przychodu, to błąd programu.")
    for czesc, waga in zip(d.czesci, d.wagi, strict=True):
        # Waga to część przychodu, więc nie może być ujemna ani większa od przychodu części.
        if waga < 0 or waga > czesc.przychod:
            raise ValueError(f"Waga części {czesc.kod} jest poza przychodem tej części, to błąd programu.")
        # Najem prywatny nie jest zwolniony, więc jego część nie ma wagi.
        if czesc.zrodlo is ZrodloPrzychodu.NAJEM_PRYWATNY and waga != Decimal(0):
            raise ValueError(f"Część najmu {czesc.kod} ma wagę, a najem nie jest zwolniony, to błąd programu.")


ZWOLNIENIE = Wybor[DaneZwolnienia](
    klucz="ryczalt.zwolnienie",
    od=OD,
    wiersze=formy_ryczaltu(zwolnienie_przychodu),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
