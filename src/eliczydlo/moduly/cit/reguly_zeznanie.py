"""Reguła `cit.zeznanie`: termin zeznania CIT-8 od końca roku podatkowego, art. 27 ust. 1 ustawy o CIT."""

from __future__ import annotations

from eliczydlo.moduly.cit.dane import DaneTerminuZeznania
from eliczydlo.moduly.cit.podstawy import BRAK_FORMA, BRAK_RYCZALT, OD_ROKU_PODATKOWEGO
from eliczydlo.silnik.firma import Forma, Opodatkowanie
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KLUCZ_WYBORU = "cit.zeznanie"
# Przepis terminu w danych przepisów. Jego dzień liczy się od końca roku, a nie od dnia wybranego przez użytkownika.
KLUCZ_TERMINU = "cit.zeznanie_termin"
# Ustalenie, pod którym termin trafia do wyniku. Usługa czyta termin po tej nazwie.
KLUCZ_USTALENIA = "termin_zeznania"


def zeznanie_termin(r: Rachunek, d: DaneTerminuZeznania) -> Obliczenie:
    r.termin(KLUCZ_TERMINU, d.koniec_roku, jako=KLUCZ_USTALENIA)
    return r.wynik()


WYBOR_ZEZNANIE: Wybor[DaneTerminuZeznania] = Wybor(
    klucz=KLUCZ_WYBORU,
    od=OD_ROKU_PODATKOWEGO,
    wiersze=(
        Wiersz(
            gdy=Gdy(forma=(Forma.SPOLKA_ZOO,), opodatkowanie=(Opodatkowanie.CIT,)),
            regula=zeznanie_termin,
            okno=Okno(OD_ROKU_PODATKOWEGO, None),
        ),
        BRAK_RYCZALT,
        BRAK_FORMA,
    ),
)

WYBORY: tuple[Wybor[DaneTerminuZeznania], ...] = (WYBOR_ZEZNANIE,)
