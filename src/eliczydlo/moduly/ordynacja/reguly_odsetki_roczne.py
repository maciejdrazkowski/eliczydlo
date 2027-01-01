"""Odsetki liczone rok po roku: część wspólna odsetek ustawowych, stałych i handlowych."""

from __future__ import annotations

from collections.abc import Callable

from eliczydlo.moduly.ordynacja.dane_odsetki_roczne import OdcinekDlugu
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.rachunek import P, Rachunek
from eliczydlo.silnik.slad import Kwota, Odcinek

# Odcinki stawek w części okresu. Drugi argument to przedrostek kluczy, bo jedna część okresu ma wiele odczytów.
type Stopy = Callable[[Okres, str], tuple[Odcinek, ...]]


def odsetki_surowe(r: Rachunek, odcinki: tuple[OdcinekDlugu, ...], stopy: Stopy, przepisy: P) -> Kwota:
    # Liczniki wszystkich odcinków w tym samym roku sumuje się przed dzieleniem przez dni roku, bo odwrotna kolejność
    # gubi grosz. Zaokrągla wołający, raz na końcu.
    liczniki: dict[int, list[Kwota]] = {}
    for n, odcinek in enumerate(odcinki, start=1):
        dlug = r.dana(f"dlug.{n}", "Dług główny w odcinku", odcinek.kwota, Jednostka.ZL)
        for czesc in odcinek.okres.lata():
            rok = czesc.od.year
            for m, stawka in enumerate(stopy(czesc, f"stopa.{n}.{rok}"), start=1):
                dni = r.dni(f"dni.{n}.{rok}.{m}", "Dni stawki", stawka.okres)
                licznik = r.iloczyn(f"licznik.{n}.{rok}.{m}", "Licznik odsetek", dlug, stawka.wartosc, dni)
                liczniki.setdefault(rok, []).append(licznik)
    roczne: list[Kwota] = []
    for rok, skladniki in sorted(liczniki.items()):
        licznik_roku = r.suma(f"licznik.{rok}", "Licznik roku", *skladniki)
        dni_roku = r.dni(f"dni_roku.{rok}", "Dni roku", Okres.rok(rok))
        roczne.append(r.iloraz(f"odsetki_roku.{rok}", "Odsetki za rok", licznik_roku, dni_roku))
    return r.suma("odsetki_surowe", "Odsetki przed zaokrągleniem", *roczne, przepisy=przepisy)
