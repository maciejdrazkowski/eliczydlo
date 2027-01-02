"""Uproszczenia formy: ustalenia polityki dla spółki z o.o. i dla osób (art. 32 ust. 7 i 8, art. 39 ust. 6 i 7)."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ksiegi.dane_korekta import DaneFormy
from eliczydlo.moduly.ksiegi.podstawy import UOR_32_7, UOR_32_8_2, UOR_39_6, UOR_39_7_2
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Forma, Ksiega
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Uproszczenia formy zaczynają się od stanu prawnego 2.11.2022 (DU/2023/120), tak jak polityka i ostrożność.
OD = date(2022, 11, 2)


def uproszczenia_formy_zoo(r: Rachunek, d: DaneFormy) -> Obliczenie:
    # Przepisy o uproszczeniach wyłączają spółki kapitałowe, więc oba ustalenia są fałszem.
    r.ustal(
        "forma_dopuszcza_amortyzacje_podatkowa", "Forma dopuszcza amortyzację podatkową", False,
        "Spółka kapitałowa nie może amortyzować według zasad podatkowych.", (UOR_32_8_2,),
    )
    r.ustal(
        "forma_dopuszcza_pominiecie_rmk", "Forma dopuszcza pominięcie RMK", False,
        "Spółka kapitałowa nie może pominąć rozliczeń międzyokresowych pracowniczych.", (UOR_39_7_2,),
    )
    return r.wynik()


def uproszczenia_formy_osoby(r: Rachunek, d: DaneFormy) -> Obliczenie:
    # Wyłączenie spółek kapitałowych nie obejmuje osób fizycznych i spółek cywilnych. Wielkość firmy sprawdza osobna reguła.
    r.ustal(
        "forma_dopuszcza_amortyzacje_podatkowa", "Forma dopuszcza amortyzację podatkową", True,
        "Uproszczenie z art. 32 ust. 7 dla jednostki mikro i małej.", (UOR_32_7,),
    )
    r.ustal(
        "forma_dopuszcza_pominiecie_rmk", "Forma dopuszcza pominięcie RMK", True,
        "Uproszczenie z art. 39 ust. 6 dla jednostki mikro i małej.", (UOR_39_6,),
    )
    return r.wynik()


WYBOR_UPROSZCZENIA_FORMY = Wybor[DaneFormy](
    klucz="ksiegi.uproszczenia_formy",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(forma=(Forma.SPOLKA_ZOO,)), regula=uproszczenia_formy_zoo, okno=Okno(OD, None)),
        Wiersz(
            gdy=Gdy(forma=(Forma.JDG, Forma.SPOLKA_CYWILNA), ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)),
            regula=uproszczenia_formy_osoby,
            okno=Okno(OD, None),
        ),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneFormy], ...] = (WYBOR_UPROSZCZENIA_FORMY,)
