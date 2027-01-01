"""Wspólne odmowy ryczałtu: kod, komunikat i zdanie „co dalej”.

Paczka 2z4 importuje te obiekty zamiast pisać własne odpowiedniki. Kod spółki z o.o. jest jeden, także w JPK_EWP.
"""

from __future__ import annotations

from eliczydlo.silnik.odmowa import OpisOdmowy

U_WSPOLNIKA = OpisOdmowy(
    kod="ryczalt.u_wspolnika",
    komunikat="Ryczałt rozlicza każdy wspólnik osobno.",
    co_dalej="Wybierz wspólnika.",
    pole=None,
    przepisy=(),
)

INNA_FORMA = OpisOdmowy(
    kod="ryczalt.inna_forma",
    komunikat="W tym okresie podatek nie jest rozliczany ryczałtem.",
    co_dalej="Sprawdź formę opodatkowania w danych firmy.",
    pole=None,
    przepisy=(),
)

SPOLKA_ZOO = OpisOdmowy(
    kod="ryczalt.spolka_zoo",
    komunikat="Spółka z o.o. nie płaci ryczałtu od przychodów ewidencjonowanych.",
    co_dalej="Użyj rozliczenia CIT.",
    pole=None,
    przepisy=(),
)

BRAK_KURSU = OpisOdmowy(
    kod="ryczalt.brak_kursu",
    komunikat="Brakuje średniego kursu euro NBP.",
    co_dalej="Pobierz kurs NBP albo wpisz go z tabeli A.",
    pole=None,
    przepisy=(),
)
