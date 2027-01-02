"""Usługa dochodów zagranicznych ryczałtu: zapis i cofnięcie wpisu kraju za rok do tabel rdzenia. Nic nie liczy.

Wpis to cztery wiersze: odpowiedzi jako oświadczenie i trzy kwoty. Cofa się je razem pod tym samym kodem.
"""

from __future__ import annotations

from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.ryczalt.dane_zagranica import (
    CofnijZagranice,
    OdpowiedziZagranicy,
    WynikZagranicy,
    ZapiszZagranice,
    kod_wpisu,
)
from eliczydlo.silnik.kodek import do_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

KODY_ODMOW: tuple[str, ...] = ("ryczalt.zagranica_zapisana", "ryczalt.zagranica_brak_wpisu")

RODZAJ_ODPOWIEDZI = "ryczalt.zagranica"
RODZAJ_PRZYCHODU = "ryczalt.zagr_przychod"
RODZAJ_PUNKTU4 = "ryczalt.zagr_punkt4"
RODZAJ_PODATKU = "ryczalt.zagr_podatek"
RODZAJE_KWOT = (RODZAJ_PRZYCHODU, RODZAJ_PUNKTU4, RODZAJ_PODATKU)
# Etykieta zapisu wpisanego przez użytkownika, jak w innych wpisach kwot rdzenia.
ZRODLO_ZAPISU = "ręcznie"


def zapisz_zagranice(k: Kontekst, p: ZapiszZagranice) -> WynikZagranicy:
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok)
    kod = kod_wpisu(p.kraj, p.metoda, p.zrodlo)
    with transakcja(k.conn):
        # Drugi wpis o tym samym kodzie rozjechałby się z pierwszym przy odczycie, więc najpierw trzeba go cofnąć.
        if rdzen_zapisy.oswiadczenie(k, RODZAJ_ODPOWIEDZI, kod, okres, osoba_id) is not None:
            raise Odmowa(
                "ryczalt.zagranica_zapisana",
                f"Kraj {p.kraj} za {p.rok} rok jest już zapisany dla tego źródła.",
                "Cofnij wpis, zanim zapiszesz go ponownie.",
                pole="kraj",
            )
        odpowiedzi = OdpowiedziZagranicy(p.raj, p.punkt4_powiazany)
        rdzen_zapisy.zapisz_oswiadczenie(k, RODZAJ_ODPOWIEDZI, kod, okres, do_json(odpowiedzi), None, osoba_id)
        for rodzaj, kwota in (
            (RODZAJ_PRZYCHODU, p.przychod),
            (RODZAJ_PUNKTU4, p.punkt4),
            (RODZAJ_PODATKU, p.podatek_zaplacony),
        ):
            rdzen_zapisy.wpisz_kwote(k, rodzaj, kod, okres, kwota, ZRODLO_ZAPISU, osoba_id)
    return WynikZagranicy(p.rok, p.wspolnik_id, kod, f"Zapisano kraj {p.kraj} za {p.rok} rok.")


def cofnij_zagranice(k: Kontekst, p: CofnijZagranice) -> WynikZagranicy:
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok)
    with transakcja(k.conn):
        oswiadczenie = rdzen_zapisy.oswiadczenie(k, RODZAJ_ODPOWIEDZI, p.kod, okres, osoba_id)
        if oswiadczenie is None:
            raise Odmowa(
                "ryczalt.zagranica_brak_wpisu",
                f"Nie ma zapisanego wpisu {p.kod} za {p.rok} rok.",
                "Wybierz wpis z listy.",
                pole="kod",
            )
        for rodzaj in RODZAJE_KWOT:
            for kwota in rdzen_zapisy.kwoty_wpisane(k, rodzaj, okres, osoba_id):
                if kwota.kod == p.kod:
                    rdzen_zapisy.cofnij_kwote(k, kwota.id, p.powod)
        rdzen_zapisy.cofnij_oswiadczenie(k, oswiadczenie.id, p.powod)
    return WynikZagranicy(p.rok, p.wspolnik_id, p.kod, f"Cofnięto wpis {p.kod} za {p.rok} rok.")
