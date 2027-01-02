"""Wybory przepisów modułu ksiąg: rok obrotowy dla ksiąg rachunkowych, a dla KPiR i ryczałtu brak."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi import (
    reguly_dekret,
    reguly_inwentaryzacja,
    reguly_korekta,
    reguly_obowiazek,
    reguly_polityka,
    reguly_rozliczenie,
    reguly_uklad,
    reguly_uproszczenia_formy,
    reguly_waluty,
    reguly_zestawienie,
)
from eliczydlo.moduly.ksiegi.dane_okres import DaneRoku
from eliczydlo.moduly.ksiegi.podstawy import ROK
from eliczydlo.moduly.ksiegi.reguly_okres import granice_roku
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Gdy, Stan, Wiersz, Wybor

OD = date(2022, 11, 2)

ROK_OBROTOWY = Wybor[DaneRoku](
    klucz="ksiegi.rok_obrotowy",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=granice_roku, okno=Okno(OD, None)),
        Brak(
            gdy=Gdy(ksiega=(Ksiega.KPIR, Ksiega.EWIDENCJA_RYCZALTU)),
            stan=Stan.NIE_DOTYCZY,
            kod="ksiegi.nie_prowadzi_ksiag",
            komunikat="Firma nie prowadzi ksiąg rachunkowych w tym dniu.",
            co_dalej="Jeżeli firma przeszła na księgi rachunkowe, zmień rodzaj księgi w danych firmy.",
            okno=Okno(OD, None),
            przepisy=(ROK,),
        ),
    ),
)

KODY_ODMOW: tuple[str, ...] = (
    *reguly_korekta.KODY_ODMOW,
    *reguly_dekret.KODY_ODMOW,
    *reguly_polityka.KODY_ODMOW,
    *reguly_obowiazek.KODY_ODMOW,
    *reguly_uklad.KODY_ODMOW,
    *reguly_waluty.KODY_ODMOW,
)

WYBORY = (
    ROK_OBROTOWY,
    *reguly_korekta.WYBORY,
    *reguly_uproszczenia_formy.WYBORY,
    *reguly_dekret.WYBORY,
    *reguly_polityka.WYBORY,
    *reguly_rozliczenie.WYBORY,
    *reguly_inwentaryzacja.WYBORY,
    *reguly_obowiazek.WYBORY,
    reguly_uklad.WYBOR_UKLAD,
    *reguly_waluty.WYBORY,
    reguly_zestawienie.WYBOR_UZGODNIENIE,
)
