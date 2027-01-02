"""Usługa wyborów do zeznania: odczyt wyborów roku i zapis, który cofa poprzedni wpis w tej samej transakcji."""

from __future__ import annotations

from eliczydlo.moduly.pit.dane_zeznanie_wybory import WyboryZeznania
from eliczydlo.moduly.pit.osoba import osoba_podatnika
from eliczydlo.moduly.pit.reguly_zeznanie_wybory import sprawdz_wybory
from eliczydlo.moduly.pit.usluga_zeznanie_termin import dzien_cech
from eliczydlo.moduly.rdzen import usluga_zapisy
from eliczydlo.silnik.kodek import do_json, z_json
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.transakcja import transakcja

# Wybory trzymają się w oświadczeniach rdzenia przy osobie. Kod `rok` to nazwa pola, a rok podaje okres.
RODZAJ_WYBOROW = "pit.zeznanie_wybory"
KOD_WYBOROW = "rok"
POWOD_ZMIANY_WYBOROW = "Zmiana wyborów do zeznania."


def wybory_zeznania(k: Kontekst, rok: int, wspolnik_id: str | None) -> WyboryZeznania | None:
    osoba_id = osoba_podatnika(k, wspolnik_id)
    wpis = usluga_zapisy.oswiadczenie(k, RODZAJ_WYBOROW, KOD_WYBOROW, Okres.rok(rok), osoba_id)
    return None if wpis is None else z_json(WyboryZeznania, wpis.wartosc)


def zapisz_wybory(k: Kontekst, wybory: WyboryZeznania) -> None:
    osoba_id = osoba_podatnika(k, wybory.wspolnik_id)
    okres = Okres.rok(wybory.rok)
    # Forma liczy się z cech z dnia, od którego zależy cała reguła zeznania, a nie z dzisiejszego dnia.
    dzien = dzien_cech(k, wybory.wspolnik_id, wybory.rok)
    if wybory.wspolnik_id is None:
        cechy = k.firma.na_dzien(dzien)
    else:
        cechy = k.firma.cechy_wspolnika(wybory.wspolnik_id, dzien)
    sprawdz_wybory(wybory, cechy.opodatkowanie)
    with transakcja(k.conn):
        # Dwie czynne odpowiedzi za ten sam rok dałyby niejednoznaczny odczyt, więc poprzednia cofa się w tej transakcji.
        czynny = usluga_zapisy.oswiadczenie(k, RODZAJ_WYBOROW, KOD_WYBOROW, okres, osoba_id)
        if czynny is not None:
            usluga_zapisy.cofnij_oswiadczenie(k, czynny.id, POWOD_ZMIANY_WYBOROW)
        usluga_zapisy.zapisz_oswiadczenie(k, RODZAJ_WYBOROW, KOD_WYBOROW, okres, do_json(wybory), None, osoba_id)
