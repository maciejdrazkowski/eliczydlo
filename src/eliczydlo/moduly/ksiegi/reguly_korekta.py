"""Korekta zapisów: dowód korygujący ma tylko kwoty dodatnie albo tylko ujemne (art. 25 ust. 1 pkt 2 i ust. 2)."""

from __future__ import annotations

from eliczydlo.moduly.ksiegi.dane_korekta import DaneKorekty
from eliczydlo.moduly.ksiegi.podstawy import OD, UOR_25_1_2, UOR_25_2
from eliczydlo.moduly.ksiegi.reguly_wspolne import brak_ksiag
from eliczydlo.silnik.firma import Ksiega
from eliczydlo.silnik.kwoty import Jednostka
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Rachunek, Relacja
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

KODY_ODMOW: tuple[str, ...] = ("ksiegi.korekta_mieszane_znaki",)


def korekta_zapisow(r: Rachunek, d: DaneKorekty) -> Obliczenie:
    najmniejsza = r.dana("najmniejsza", "Najmniejsza kwota pozycji", d.najmniejsza, Jednostka.ZL)
    najwieksza = r.dana("najwieksza", "Największa kwota pozycji", d.najwieksza, Jednostka.ZL)
    zero = r.zero("zero", "Zero", "granica znaku kwoty", ())
    tylko_dodatnie = r.porownaj(
        "tylko_dodatnie", "Wszystkie kwoty dodatnie", najmniejsza, Relacja.WIEKSZE, zero, (UOR_25_1_2, UOR_25_2),
    )
    tylko_ujemne = r.porownaj(
        "tylko_ujemne", "Wszystkie kwoty ujemne", najwieksza, Relacja.MNIEJSZE, zero, (UOR_25_1_2, UOR_25_2),
    )
    # Zero nie jest ani dodatnie, ani ujemne, więc dowód z zerem i kwotą jednego znaku też jest odmową.
    if not tylko_dodatnie and not tylko_ujemne:
        raise Odmowa(
            kod="ksiegi.korekta_mieszane_znaki",
            komunikat="Korekta ma kwoty dodatnie i ujemne albo zero.",
            co_dalej="Zapisz dwa dowody korygujące: osobno kwoty dodatnie, osobno ujemne.",
            pole="najmniejsza",
            przepisy=(UOR_25_1_2, UOR_25_2),
        )
    return r.wynik()


WYBOR_KOREKTA_ZAPISOW = Wybor[DaneKorekty](
    klucz="ksiegi.korekta_zapisow",
    od=OD,
    wiersze=(
        Wiersz(gdy=Gdy(ksiega=(Ksiega.KSIEGI_RACHUNKOWE,)), regula=korekta_zapisow, okno=Okno(OD, None)),
        brak_ksiag(OD),
    ),
)

WYBORY: tuple[Wybor[DaneKorekty], ...] = (WYBOR_KOREKTA_ZAPISOW,)
