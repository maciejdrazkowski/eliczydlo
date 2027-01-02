"""Granica 26. roku życia dla ucznia i studenta: jeden wzór, z którego korzysta także tytuł ubezpieczeń."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.place.dane_tytul import DaneStudenta
from eliczydlo.moduly.place.podstawy import SUS_6_4
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.rachunek import Relacja, Rachunek
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Gdy, Wiersz, Wybor

# Stan prawny od początku 2026 roku, tak jak w pozostałych wyborach płac.
OD = date(2026, 1, 1)


def student_do_26(r: Rachunek, data_urodzenia: date, dzien: date) -> bool:
    # Dzień 26. urodzin liczy się od daty urodzenia. Osoba urodzona 29 lutego dostaje w roku zwykłym 28 lutego,
    # więc przesunięcie nie odmawia.
    urodziny_26 = r.przesun(
        "urodziny_26", "Dzień 26. urodzin", data_urodzenia, r.przepis("place.wiek_ucznia_zlecenie"), (SUS_6_4,),
    )
    return r.porownaj_dni("przed_26", "Dzień przed 26. urodzinami", dzien, Relacja.MNIEJSZE, urodziny_26, (SUS_6_4,))


def student(r: Rachunek, d: DaneStudenta) -> Obliczenie:
    wynik = student_do_26(r, d.data_urodzenia, d.dzien)
    r.ustal(
        "student_do_26", "Student do 26. roku życia", wynik,
        "Uczeń albo student do ukończenia 26 lat nie podlega obowiązkowo emerytalnemu i rentowym.", (SUS_6_4,),
    )
    return r.wynik()


WYBOR_STUDENTA: Wybor[DaneStudenta] = Wybor(
    klucz="place.student",
    od=OD,
    wiersze=(Wiersz(gdy=Gdy(), regula=student, okno=Okno(OD, None)),),
)
