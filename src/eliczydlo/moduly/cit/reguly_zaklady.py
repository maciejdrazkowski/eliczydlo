"""Reguła informacji o zakładach CIT-ST, art. 28 ust. 1 ustawy o CIT: obowiązek i zatrudnieni według stanu na 31 grudnia.

Obowiązek ma spółka, której choć jeden zakład leży w innej gminie niż siedziba. Ryczałt od dochodów spółek ma ten sam
obowiązek, bo ust. 2 odsyła do ust. 1. Zatrudnieni to osoby, więc kwota idzie w sztukach, a nie w złotych.
"""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.moduly.cit.dane_zaklady import DaneZaklady
from eliczydlo.moduly.cit.podstawy import BRAK_FORMA, CIT_28_1, OD_ROKU_PODATKOWEGO
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

_KLUCZ_TERMIN = "cit.informacja_zaklady_termin"
_GDY_SPOLKA_CIT = Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT, Opodatkowanie.CIT_ESTONSKI))
_OKNO_OD_ROKU = Okno(OD_ROKU_PODATKOWEGO, None)


def informacja_zaklady(r: Rachunek, d: DaneZaklady) -> Obliczenie:
    """Obowiązek, zatrudnieni i termin informacji CIT-ST. Termin liczy się od 31 grudnia roku, którego dotyczy stan."""
    zatrudnieni = tuple(
        r.dana(
            f"zaklad.{numer}.zatrudnieni", f"Zatrudnieni, {zaklad.gmina}", Decimal(zaklad.zatrudnieni), Jednostka.SZTUKI,
        )
        for numer, zaklad in enumerate(d.zaklady)
    )
    razem = r.suma(
        "zatrudnieni_razem", "Zatrudnieni razem", *zatrudnieni, przepisy=(CIT_28_1,), jednostka=Jednostka.SZTUKI,
    )
    poza_siedziba = any(zaklad.gmina != d.gmina_siedziby for zaklad in d.zaklady)
    r.ustal(
        "obowiazek", "Zakład w innej gminie niż siedziba", poza_siedziba,
        "Choć jeden zakład leży w innej gminie niż siedziba.", (CIT_28_1,),
    )
    r.termin(_KLUCZ_TERMIN, r.dzien, wersja_na=r.dzien)
    return r.wynik(razem)


WYBOR_ZAKLADY: Wybor[DaneZaklady] = Wybor(
    klucz="cit.informacja_zaklady",
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(gdy=_GDY_SPOLKA_CIT, regula=informacja_zaklady, okno=_OKNO_OD_ROKU),
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneZaklady], ...] = (WYBOR_ZAKLADY,)
