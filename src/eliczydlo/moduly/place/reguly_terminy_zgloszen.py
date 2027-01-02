"""Reguła terminu zgłoszenia do ZUS: art. 18 ust. 12, umowa o dzieło i decyzja PIP (SUS art. 36 ust. 4e, 5a, 12, 17)."""

from __future__ import annotations

from datetime import date
from typing import assert_never

from eliczydlo.moduly.place.dane_terminy_zgloszen import DaneTerminuZgloszenia, ZdarzenieZgloszenia
from eliczydlo.moduly.place.podstawy import SUS_36_5A
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Przepis o terminach z art. 18 ust. 12 i o umowie o dzieło obowiązuje od stanu prawnego DU/2026/1474.
OD_SZCZEGOLNY = date(2026, 10, 4)

KLUCZ_TERMINU = "termin"


def _termin_szczegolny(r: Rachunek, d: DaneTerminuZgloszenia) -> Obliczenie:
    zdarzenie = r.dzien
    match d.zdarzenie:
        case ZdarzenieZgloszenia.POWSTANIE_ART_18:
            # Termin składek już ma swoje przesunięcie z terminu składek, więc tu się go nie przesuwa.
            if d.termin_skladek is None:
                raise Odmowa(
                    "place.brak_terminu_skladek",
                    "Dla tego pracownika termin zgłoszenia zależy od terminu składek.",
                    "Podaj termin składek za miesiąc zatrudnienia.",
                    pole="termin_skladek",
                    przepisy=(SUS_36_5A,),
                )
            r.ustal(
                KLUCZ_TERMINU,
                "Termin zgłoszenia pracownika z art. 18 ust. 12",
                d.termin_skladek,
                "Termin składek za miesiąc powstania obowiązku.",
                (SUS_36_5A,),
            )
        case ZdarzenieZgloszenia.USTANIE_ART_18:
            r.termin("place.termin_wyrejestrowania_art18", zdarzenie, jako=KLUCZ_TERMINU)
        case ZdarzenieZgloszenia.UMOWA_O_DZIELO:
            r.termin("place.termin_rud", zdarzenie, jako=KLUCZ_TERMINU)
        case ZdarzenieZgloszenia.DECYZJA_PIP:
            r.termin("place.termin_zgloszenia_po_decyzji_pip", zdarzenie, jako=KLUCZ_TERMINU)
        case _:
            assert_never(d.zdarzenie)
    return r.wynik()


WYBOR_TERMIN_ZGLOSZENIA_SZCZEGOLNY: Wybor[DaneTerminuZgloszenia] = Wybor(
    klucz="place.termin_zgloszenia_szczegolny",
    od=OD_SZCZEGOLNY,
    wiersze=(Wiersz(gdy=Gdy(), regula=_termin_szczegolny, okno=Okno(OD_SZCZEGOLNY, None)),),
)
