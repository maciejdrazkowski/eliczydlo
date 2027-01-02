"""Usługa prawa do korekty przy postępowaniach z art. 81b: liczy bez zapisu, a przed zapisem korekty odmawia."""

from __future__ import annotations

from datetime import date

from eliczydlo.moduly.ordynacja.dane_korekta import DaneKorekty81b, PrzyczynaKorekty
from eliczydlo.moduly.ordynacja.dane_postepowania import PodatekPostepowania
from eliczydlo.moduly.ordynacja.reguly_korekta import PRAWO_DO_KOREKTY, odmowa_przyczyny
from eliczydlo.moduly.ordynacja.usluga_kontrola_kas import sprawdz_korekte_kas
from eliczydlo.moduly.ordynacja.usluga_postepowania import postepowania
from eliczydlo.silnik.kontekst import Kontekst
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.okres import Okres
from eliczydlo.silnik.slad import Obliczenie


def prawo_do_korekty(
    k: Kontekst, podatek: PodatekPostepowania, okres: Okres, dzien: date, korekty_zlozone: tuple[date, ...]
) -> Obliczenie:
    dane = DaneKorekty81b(
        dzien=dzien,
        postepowania=postepowania(k, podatek, okres),
        korekty_zlozone=korekty_zlozone,
    )
    return policz(PRAWO_DO_KOREKTY, dane, cechy=k.firma.na_dzien(dzien), na_dzien=dzien, przepisy=k.przepisy)


def sprawdz_korekte(
    k: Kontekst, podatek: PodatekPostepowania, okres: Okres, dzien: date, korekty_zlozone: tuple[date, ...]
) -> None:
    wynik = prawo_do_korekty(k, podatek, okres, dzien, korekty_zlozone)
    if wynik.ustalenie("wolno").wartosc is not True:
        przyczyna = PrzyczynaKorekty[str(wynik.ustalenie("przyczyna").wartosc)]
        raise odmowa_przyczyny(przyczyna)
    # Kontrola celno-skarbowa dokłada własne okna, więc jej reguła liczy się po art. 81b.
    sprawdz_korekte_kas(k, podatek, okres, dzien)
