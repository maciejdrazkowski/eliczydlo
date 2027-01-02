"""Dochód z informacji o dochodach: przychód minus koszty jednego źródła, bez łączenia źródeł."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.pit.dane_informacje import DaneDochoduZInformacji
from eliczydlo.moduly.pit.podstawy import PIT_9_2
from eliczydlo.moduly.pit.reguly_wspolne import brak_nie_osoba
from eliczydlo.silnik.firma import Forma
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny tekstu DU/2025/163, najstarszego przeczytanego dla art. 9 ust. 2.
OD = date(2025, 1, 9)

KODY_ODMOW: tuple[str, ...] = (
    "pit.informacja_nip",
    "pit.informacja_rok",
    "pit.informacja_zrodlo",
    "pit.kwota_ujemna",
    "pit.informacja_zwolnione",
    "pit.informacja_nie_ma",
)


def dochod_z_informacji(r: Rachunek, d: DaneDochoduZInformacji) -> Obliczenie:
    przychody = tuple(
        r.dana(f"przychod.{nr}", f"Przychód z informacji {nr}", p.przychod, Jednostka.ZL)
        for nr, p in enumerate(d.pozycje, start=1)
    )
    koszty = tuple(
        r.dana(f"koszty.{nr}", f"Koszty z informacji {nr}", p.koszty, Jednostka.ZL)
        for nr, p in enumerate(d.pozycje, start=1)
    )
    przychod = r.suma("przychod_zrodla", "Przychód ze źródła", *przychody)
    koszty_zrodla = r.suma("koszty_zrodla", "Koszty źródła", *koszty)
    r.porownaj(
        "jest_dochod",
        "Przychód nie mniejszy niż koszty",
        przychod,
        Relacja.NIE_MNIEJSZE,
        koszty_zrodla,
        przepisy=(PIT_9_2,),
    )
    # Zero to granica, od której liczy się nadwyżka i strata z tej samej pary sum (art. 9 ust. 2), więc ma te źródła.
    zero = r.zero(
        "zero_wyniku", "Zero", "nadwyżki albo straty nie ma", (PIT_9_2,), skladniki=(przychod, koszty_zrodla)
    )
    roznica_dochodu = r.roznica("roznica_dochodu", "Przychód minus koszty", przychod, koszty_zrodla, przepisy=(PIT_9_2,))
    roznica_straty = r.roznica("roznica_straty", "Koszty minus przychód", koszty_zrodla, przychod, przepisy=(PIT_9_2,))
    # Straty jednego źródła nie zmniejszają dochodu innego, więc każde źródło liczy się osobno.
    dochod = r.wieksza("dochod", "Dochód ze źródła", roznica_dochodu, zero, przepisy=(PIT_9_2,))
    strata = r.wieksza("strata", "Strata ze źródła", roznica_straty, zero, przepisy=(PIT_9_2,))
    return r.wynik(dochod, strata)


# Dochody spoza działalności liczą się tak samo przy każdej formie podatku firmy, więc wiersz nie patrzy na opodatkowanie.
DOCHOD_Z_INFORMACJI = Wybor[DaneDochoduZInformacji](
    klucz="pit.dochod_z_informacji",
    od=OD,
    wiersze=(
        Wiersz(Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA)), dochod_z_informacji, Okno(OD, None)),
        brak_nie_osoba(OD),
    ),
)
