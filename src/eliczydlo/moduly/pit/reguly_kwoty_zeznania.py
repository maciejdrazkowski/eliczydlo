"""Reguły kwot dodatkowych zeznania: darowizna na liniowym i zwrot kwot odliczonych wchodzący w rok zwrotu."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_kwoty_zeznania import DaneDarowizny, DaneZwrotow
from eliczydlo.moduly.pit.podstawy import PIT_30C_2_4, PIT_45_3A
from eliczydlo.moduly.pit.reguly_wspolne import f_liniowy, f_osoba
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Podmiot, Wybor

# Stan prawny DU/2026/592, od którego obowiązuje limit darowizny i zwrot; wcześniejsze dni zostają bez reguły.
OD = date(2026, 4, 1)

# Kody odmów tego tematu są w usłudze zapisu, a reguły same nie odmawiają.
KODY_ODMOW: tuple[str, ...] = (
    "pit.zeznanie_kwota_brak_kraju",
    "pit.zeznanie_kwota_zbedny_kraj",
    "pit.zeznanie_kwota_ujemna",
    "pit.zeznanie_kwota_jest",
    "pit.zagranica_podatek_bez_dochodu",
    "pit.zagranica_zwolniony_tylko_skala",
    "pit.zeznanie_kwota_zdrowotna_bez_uzycia",
    "pit.darowizna_zawodowa_tylko_liniowy",
    "pit.zeznanie_kwoty_nie_dotycza",
)


def darowizna_liniowego(r: Rachunek, d: DaneDarowizny) -> Obliczenie:
    kwota = r.dana("darowizna", "Darowizna", d.kwota, Jednostka.ZL)
    dochod = r.dana("dochod_po_stracie", "Dochód po stracie", d.dochod_po_stracie, Jednostka.ZL)
    udzial = r.przepis("pit.darowizny_limit_udzial", jako="darowizny.udzial")
    surowy = r.iloczyn(
        "darowizny.limit_surowy", "Udział procentowy dochodu", dochod, udzial, przepisy=(PIT_30C_2_4,)
    )
    # Limit nie może być ujemny: przy stracie mnożenie dawałoby ujemną kwotę, a limit to zero.
    zero = r.zero(
        "darowizny.limit_zero", "Zero jako dolna granica limitu", "Przy stracie limitu darowizn nie ma.",
        (PIT_30C_2_4,),
    )
    limit = r.wieksza("darowizny.limit", "Limit darowizn", surowy, zero, przepisy=(PIT_30C_2_4,))
    odliczenie = r.mniejsza("odliczenie", "Darowizna do odliczenia", kwota, limit, przepisy=(PIT_30C_2_4,))
    return r.wynik(odliczenie)


def doliczenie_zwrotow(r: Rachunek, d: DaneZwrotow) -> Obliczenie:
    # Zwrot trafia do dochodu i podatku roku otrzymania zwrotu, więc te kwoty niesie wynik bez dalszego przeliczania.
    dochod = r.dana("zwrot_od_dochodu", "Zwrot kwot odliczonych od dochodu", d.od_dochodu, Jednostka.ZL)
    podatek = r.dana("zwrot_od_podatku", "Zwrot kwot odliczonych od podatku", d.od_podatku, Jednostka.ZL)
    do_dochodu = r.suma("do_dochodu", "Zwrot kwot odliczonych od dochodu", dochod, przepisy=(PIT_45_3A,))
    do_podatku = r.suma("do_podatku", "Zwrot kwot odliczonych od podatku", podatek, przepisy=(PIT_45_3A,))
    return r.wynik(do_dochodu, do_podatku)


DAROWIZNA_LINIOWEGO = Wybor[DaneDarowizny](
    klucz="pit.darowizna_liniowego",
    od=OD,
    wiersze=f_liniowy(OD, darowizna_liniowego),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

DOLICZENIE_ZWROTOW = Wybor[DaneZwrotow](
    klucz="pit.doliczenie_zwrotow",
    od=OD,
    wiersze=f_osoba(OD, doliczenie_zwrotow, doliczenie_zwrotow, None),
    dotyczy=(Podmiot.FIRMA, Podmiot.WSPOLNIK),
)

WYBORY: tuple[Wybor[DaneDarowizny] | Wybor[DaneZwrotow], ...] = (DAROWIZNA_LINIOWEGO, DOLICZENIE_ZWROTOW)
