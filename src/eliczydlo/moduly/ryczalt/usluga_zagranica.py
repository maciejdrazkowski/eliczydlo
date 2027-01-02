"""Usługa dochodów zagranicznych ryczałtu: zapis i cofnięcie wpisu kraju za rok do tabel rdzenia. Nic nie liczy.

Wpis to cztery wiersze: odpowiedzi jako oświadczenie i trzy kwoty. Cofa się je razem pod tym samym kodem.
"""

from __future__ import annotations

import re

from eliczydlo.moduly.rdzen import usluga_osoby as rdzen_osoby
from eliczydlo.moduly.rdzen import usluga_zapisy as rdzen_zapisy
from eliczydlo.moduly.ryczalt.dane_zagranica import (
    CofnijZagranice,
    MetodaZagraniczna,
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

KODY_ODMOW: tuple[str, ...] = ("ryczalt.zagranica_zapisana", "ryczalt.zagranica_brak_wpisu", "ryczalt.zagranica_kraj")

# Kod kraju to dwie wielkie litery, bo kod wpisu i reguła rozliczają kraje właśnie po nim.
_KRAJ = re.compile(r"[A-Z]{2}")

RODZAJ_ODPOWIEDZI = "ryczalt.zagranica"
RODZAJ_PRZYCHODU = "ryczalt.zagr_przychod"
RODZAJ_PUNKTU4 = "ryczalt.zagr_punkt4"
RODZAJ_PODATKU = "ryczalt.zagr_podatek"
RODZAJE_KWOT = (RODZAJ_PRZYCHODU, RODZAJ_PUNKTU4, RODZAJ_PODATKU)
# Etykieta zapisu wpisanego przez użytkownika, jak w innych wpisach kwot rdzenia.
ZRODLO_ZAPISU = "ręcznie"


def zapisz_zagranice(k: Kontekst, p: ZapiszZagranice) -> WynikZagranicy:
    if _KRAJ.fullmatch(p.kraj) is None:
        raise Odmowa(
            "ryczalt.zagranica_kraj",
            "Kod kraju to dwie wielkie litery, np. DE.",
            "Popraw kod kraju.",
            pole="kraj",
        )
    osoba_id = rdzen_osoby.osoba_wspolnika(k, p.wspolnik_id)
    okres = Okres.rok(p.rok)
    kod = kod_wpisu(p.kraj, p.metoda, p.zrodlo)
    with transakcja(k.conn):
        # Kraj z jednym źródłem zapisuje się raz, także inną metodą: drugi wpis dałby temu krajowi drugą część ulgi.
        for metoda in MetodaZagraniczna:
            kod_metody = kod_wpisu(p.kraj, metoda, p.zrodlo)
            if rdzen_zapisy.oswiadczenie(k, RODZAJ_ODPOWIEDZI, kod_metody, okres, osoba_id) is not None:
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
