"""Usługa czynności w zawieszeniu i po końcu działalności: stan firmy w dniu i liczenie czynności."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.rdzen.dane_czynnosc import DaneCzynnosci, SprawdzCzynnosc, StanDzialalnosci
from eliczydlo.moduly.rdzen.reguly_czynnosc import CZYNNOSC_W_ZAWIESZENIU
from eliczydlo.moduly.rdzen.usluga_dzialalnosc import dzien_zaprzestania, zawieszenia
from eliczydlo.moduly.rdzen.usluga_firma import poczatek_dzialalnosci
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def stan_na_dzien(k: Kontekst, dzien: date) -> StanDzialalnosci:
    """Stan firmy w tym dniu. Ostatni dzień działalności to dzień działania, a dzień po nim to koniec."""
    if dzien < poczatek_dzialalnosci(k):
        return StanDzialalnosci.PRZED_ROZPOCZECIEM
    koniec = dzien_zaprzestania(k)
    if koniec is not None and dzien > koniec:
        return StanDzialalnosci.ZAKONCZONA
    if zawieszenia(k, Okres(dzien, dzien)):
        return StanDzialalnosci.ZAWIESZONA
    return StanDzialalnosci.DZIALA


def sprawdz_czynnosc(k: Kontekst, p: SprawdzCzynnosc) -> Obliczenie:
    """Liczy, czy wolno wykonać czynność w tym dniu. Po końcu cechy firmy są z jej ostatniego dnia."""
    stan = stan_na_dzien(k, p.dzien)
    dzien_cech = p.dzien
    if stan is StanDzialalnosci.ZAKONCZONA:
        koniec = dzien_zaprzestania(k)
        if koniec is None:
            raise ValueError("Stan zakończona bez dnia zakończenia to błąd programu.")
        dzien_cech = koniec
    return policz(
        CZYNNOSC_W_ZAWIESZENIU,
        DaneCzynnosci(stan, p.czynnosc),
        cechy=k.firma.na_dzien(dzien_cech),
        na_dzien=p.dzien,
        przepisy=k.przepisy,
    )
