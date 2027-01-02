"""Kwalifikacja składnika: koszt od razu, koszt do roku, ewidencja środków trwałych albo bez amortyzacji (PIT, KPiR)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.moduly.kpir.dane_srodki import DaneKwalifikacji, RodzajMajatku, WyborDoProgu
from eliczydlo.moduly.kpir.dane_srodki_wnip import DaneWartosciFirmy
from eliczydlo.moduly.kpir.podstawy import (
    PIT_22A_1,
    PIT_22B_1,
    PIT_22B_2_1,
    PIT_22C,
    PIT_22D_1,
    PIT_22D_2,
    PIT_22F_3,
    PIT_22N_4,
)
from eliczydlo.moduly.kpir.reguly_srodki_wnip import WYBOR_WARTOSCI_FIRMY
from eliczydlo.moduly.kpir.reguly_srodki_wspolne import odpisy_pit
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Wybor

# Pierwszy dzień, od którego program zna brzmienie art. 22a do 22n, na którym opiera się ta kwalifikacja.
OD_KWALIFIKACJI = date(2025, 1, 9)

KODY_ODMOW: tuple[str, ...] = (
    "kpir.skladnik_prywatny",
    "kpir.wnip_wlasne",
    "kpir.brak_sposobu_firmy",
    "kpir.brak_wyboru_do_progu",
)


def _bez_amortyzacji(r: Rachunek) -> Obliczenie:
    r.ustal("tryb", "Sposób ujęcia składnika", "bez_amortyzacji", "Składnik nie podlega amortyzacji", (PIT_22C,))
    return r.wynik()


def kwalifikacja(r: Rachunek, d: DaneKwalifikacji) -> Obliczenie:
    if not d.na_dzialalnosc:
        raise Odmowa(
            "kpir.skladnik_prywatny",
            "Składnik nie służy działalności, więc nie wchodzi do ewidencji.",
            "Zaznacz użycie w działalności albo nie dodawaj składnika.",
            przepisy=(PIT_22A_1,),
        )
    if d.rodzaj is RodzajMajatku.PRAWO and d.nabyte_od_innego is not True:
        raise Odmowa(
            "kpir.wnip_wlasne",
            "Prawo wytworzone samodzielnie nie jest wartością niematerialną i prawną.",
            "Wpisz wydatki do księgi jako zwykłe koszty.",
            przepisy=(PIT_22B_1,),
        )
    if d.rodzaj in (RodzajMajatku.GRUNT, RodzajMajatku.MIESZKANIE, RodzajMajatku.DZIELO_SZTUKI):
        return _bez_amortyzacji(r)
    if d.rodzaj is RodzajMajatku.WARTOSC_FIRMY:
        sposob = d.sposob_powstania_firmy
        if sposob is None:
            raise Odmowa(
                "kpir.brak_sposobu_firmy",
                "Nie podano, jak powstała wartość firmy.",
                "Wybierz sposób z listy.",
                pole="sposob_powstania_firmy",
                przepisy=(PIT_22B_2_1,),
            )
        firma = r.policz(
            WYBOR_WARTOSCI_FIRMY, DaneWartosciFirmy(sposob_powstania_firmy=sposob), na_dzien=d.data_przyjecia,
        )
        if firma.ustalenie("amortyzowana").wartosc is not True:
            return _bez_amortyzacji(r)

    wartosc = r.dana("wartosc_poczatkowa", "Wartość początkowa", d.wartosc_poczatkowa, Jednostka.ZL)
    prog = r.przepis("kpir.prog_amortyzacji")
    do_progu = r.porownaj(
        "do_progu", "Wartość nie przekracza progu", wartosc, Relacja.NIE_WIEKSZE, prog, (PIT_22D_1, PIT_22F_3),
    )

    # Składniki innych rodzajów amortyzuje się niezależnie od okresu używania (art. 22a ust. 2, art. 22b ust. 2),
    # więc dla nich traktuje się je jak używane dłużej niż rok.
    dluzej_niz_rok = True
    if d.rodzaj in (RodzajMajatku.RZECZ, RodzajMajatku.PRAWO):
        okres = r.dana(
            "okres_uzywania", "Przewidywany okres używania", Decimal(d.okres_uzywania_miesiecy), Jednostka.MIESIACE,
        )
        limit = r.przepis("kpir.srodek_okres_uzywania")
        dluzej_niz_rok = r.porownaj(
            "ponad_rok", "Okres używania dłuższy niż rok", okres, Relacja.WIEKSZE, limit, (PIT_22A_1, PIT_22B_1),
        )

    if do_progu and d.wybor_do_progu is None:
        raise Odmowa(
            "kpir.brak_wyboru_do_progu",
            "Nie wybrano, czy składnik ma być kosztem od razu, czy trafić do ewidencji.",
            "Wybierz jedną z dwóch możliwości.",
            pole="wybor_do_progu",
            przepisy=(PIT_22D_1,),
        )
    if do_progu and d.wybor_do_progu is WyborDoProgu.KOSZT_OD_RAZU:
        tryb = "koszt_od_razu"
    elif not dluzej_niz_rok:
        # Składnik używany nie dłużej niż rok idzie do kosztów; ponad próg koszt rozkłada się do końca roku.
        tryb = "koszt_od_razu" if do_progu else "koszt_do_roku"
    else:
        tryb = "amortyzacja"
    r.ustal("tryb", "Sposób ujęcia składnika", tryb, "Wynik progu, wyboru i okresu używania", (PIT_22D_1, PIT_22F_3))

    if tryb == "koszt_od_razu" and dluzej_niz_rok:
        # Składnik dłużej niż rok w koszcie od razu wraca do ewidencji w miesiącu oddania do używania (art. 22d ust. 1).
        r.ustal(
            "miesiac_kosztu", "Miesiąc zaliczenia do kosztów", date(d.data_przyjecia.year, d.data_przyjecia.month, 1),
            "Pierwszy dzień miesiąca oddania do używania", (PIT_22D_1,),
        )

    najpozniej = r.koniec_miesiaca(
        "najpozniejsze_wprowadzenie", "Najpóźniejszy dzień wprowadzenia", d.data_przyjecia, (PIT_22D_2, PIT_22N_4),
    )
    if d.data_wprowadzenia is not None:
        r.porownaj_dni(
            "ujawnienie", "Wprowadzenie po terminie jest ujawnieniem", d.data_wprowadzenia, Relacja.WIEKSZE, najpozniej,
            (PIT_22D_2,),
        )
    return r.wynik()


WYBOR_KWALIFIKACJI = Wybor[DaneKwalifikacji](
    klucz="kpir.kwalifikacja",
    od=OD_KWALIFIKACJI,
    wiersze=odpisy_pit(kwalifikacja, Okno(OD_KWALIFIKACJI, None)),
)
