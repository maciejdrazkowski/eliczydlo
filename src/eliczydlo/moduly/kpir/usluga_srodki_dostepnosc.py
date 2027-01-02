"""Dostępność operacji na środkach trwałych według formy firmy. Niczego nie zapisuje.

Po zakończeniu działalności liczą się cechy z ostatniego dnia działalności, tak jak przy zbyciu.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.kpir.reguly_srodki_wspolne import brak_ryczalt_bez_kosztow, brak_spolka_cit
from eliczydlo.moduly.rdzen.usluga import dzien_zaprzestania
from eliczydlo.silnik.firma import Cechy
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.odmowa import OpisOdmowy
from eliczydlo.silnik.okres import Okno
from eliczydlo.silnik.wybor import Brak, Dostepnosc, Stan


def _cechy(k: Kontekst, dzien: date) -> Cechy:
    koniec = dzien_zaprzestania(k)
    return k.firma.na_dzien(dzien if koniec is None else min(dzien, koniec))


def _dostepnosc(cechy: Cechy, braki: tuple[Brak, ...]) -> Dostepnosc:
    # Pierwszy brak, którego cechy pasują, daje odmowę z tym samym tekstem co wiersz wyboru.
    for brak in braki:
        if brak.gdy.pasuje(cechy):
            return Dostepnosc(
                brak.stan,
                OpisOdmowy(
                    kod=brak.kod,
                    komunikat=brak.komunikat,
                    co_dalej=brak.co_dalej,
                    pole=None,
                    przepisy=brak.przepisy,
                ),
            )
    return Dostepnosc(Stan.LICZY, None)


def dostepnosc_pit(k: Kontekst, dzien: date) -> Dostepnosc:
    """Operacja liczona według PIT. Spółka z o.o. ma amortyzację w CIT."""
    return _dostepnosc(_cechy(k, dzien), (brak_spolka_cit(Okno(dzien, None)),))


def dostepnosc_kosztow_pit(k: Kontekst, dzien: date) -> Dostepnosc:
    """Operacja wpływająca na koszty PIT: jak `dostepnosc_pit` oraz odmowa przy ryczałcie."""
    okno = Okno(dzien, None)
    return _dostepnosc(_cechy(k, dzien), (brak_spolka_cit(okno), brak_ryczalt_bez_kosztow(okno)))
