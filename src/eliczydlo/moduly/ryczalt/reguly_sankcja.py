"""Reguła sankcji z art. 17 ryczałtu: ryczałt od przychodu, który organ określi poza ewidencją.

Reguła nic nie zapisuje i nie czyta bazy. Dane wchodzą jako `DaneSankcji`, a przepisy czyta przez `Rachunek`.
Klucze kwot: `podstawa` to przychód zaokrąglony do złotych, `ryczalt` to wynik.
"""

from __future__ import annotations

from eliczydlo.moduly.ryczalt.dane_sankcja import DaneSankcji
from eliczydlo.moduly.ryczalt.podstawy import OP_63_1, U_17_2, U_17_3
from eliczydlo.moduly.ryczalt.reguly_wspolne import OD, formy_ryczaltu
from eliczydlo.silnik.kwoty import Jednostka, Zaokraglenie
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor


def ryczalt_niezewidencjonowany(r: Rachunek, d: DaneSankcji) -> Obliczenie:
    # Podstawa opodatkowania zaokrąglana jest do pełnych złotych, więc ryczałt liczy się od tej kwoty.
    przychod = r.dana("przychod", "Przychód określony przez organ", d.przychod, Jednostka.ZL)
    podstawa = r.zaokraglij(
        "podstawa", "Przychód spoza ewidencji", przychod, Zaokraglenie.ZLOTY_OD_50_GR, (OP_63_1,)
    )
    # Ustęp 3 dla sprzedaży rolnej nie przewiduje granicy 75 %, a jego stawka jest z punktu 8.
    r.ustal(
        "sprzedaz_rolna",
        "Sprzedaż produktów rolnych",
        d.sprzedaz_rolna,
        "Przy sprzedaży rolnej stawka z punktu 8 i bez granicy 75 %.",
        (U_17_3,),
    )
    if d.sprzedaz_rolna:
        stawka = r.przepis("ryczalt.stawka_8", jako="stawka")
    else:
        stawka = r.dana("stawka", "Stawka, która byłaby zastosowana", d.stawka, Jednostka.ULAMEK)
    krotnosc = r.przepis("ryczalt.sankcja_krotnosc", jako="krotnosc")
    sankcyjna = r.iloczyn("stawka_sankcyjna", "Stawka sankcyjna", stawka, krotnosc)
    surowy = r.iloczyn("ryczalt_surowy", "Ryczałt przed granicą", podstawa, sankcyjna)
    if d.sprzedaz_rolna:
        przed_zaokragleniem = surowy
    else:
        # Ryczałt nie może być wyższy niż granica przychodu, więc większa stawka nie podnosi go ponad nią.
        granica = r.przepis("ryczalt.sankcja_granica", jako="granica")
        limit = r.iloczyn("limit", "Granica ryczałtu: przychód razy granica", podstawa, granica)
        przed_zaokragleniem = r.mniejsza(
            "ryczalt_przed_zaokragleniem", "Ryczałt po granicy", surowy, limit, przepisy=(U_17_2,)
        )
    ryczalt = r.zaokraglij(
        "ryczalt",
        "Ryczałt od przychodu spoza ewidencji",
        przed_zaokragleniem,
        Zaokraglenie.ZLOTY_OD_50_GR,
        (OP_63_1,),
    )
    return r.wynik(podstawa, ryczalt)


SANKCJA = Wybor(
    klucz="ryczalt.sankcja",
    od=OD,
    wiersze=formy_ryczaltu(ryczalt_niezewidencjonowany),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)
