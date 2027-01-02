"""Sposób wystawienia faktury w czasie awarii KSeF i w dniu jej zakończenia, z prawdziwych przepisów."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.faktury.dane import DaneSposobuWystawienia, DokumentKasowy, StanKsef, Wylaczenie
from eliczydlo.moduly.faktury.reguly import SPOSOB
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz

PRZEPISY = wczytaj()
JDG = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
KLUCZE = ("obowiazek", "mozna_poza_ksef", "mozna_w_ksef", "mozna_offline")


# Po komunikacie o zakończeniu awarii całkowitej obowiązek KSeF wraca jeszcze tego samego dnia.
@pytest.mark.parametrize(
    ("stan", "ostatni_dzien", "wylaczenie", "oczekiwane"),
    [
        pytest.param(StanKsef.AWARIA_CALKOWITA, False, Wylaczenie.BRAK, (False, True, False, False), id="calkowita_trwa"),
        pytest.param(StanKsef.AWARIA_CALKOWITA, True, Wylaczenie.BRAK, (True, False, True, True), id="calkowita_koniec"),
        pytest.param(StanKsef.AWARIA, False, Wylaczenie.BRAK, (True, False, False, True), id="awaria_trwa"),
        pytest.param(StanKsef.AWARIA, True, Wylaczenie.BRAK, (True, False, True, True), id="awaria_koniec"),
        pytest.param(StanKsef.NIEDOSTEPNOSC, True, Wylaczenie.BRAK, (True, False, True, True), id="niedostepnosc_koniec"),
        pytest.param(
            StanKsef.NIEDOSTEPNOSC, True, Wylaczenie.NABYWCA_OSOBA_PRYWATNA, (False, True, True, False),
            id="niedostepnosc_koniec_nabywca_prywatny",
        ),
    ],
)
def test_sposob_w_awarii_i_w_dniu_jej_konca(
    stan: StanKsef, ostatni_dzien: bool, wylaczenie: Wylaczenie, oczekiwane: tuple[bool, bool, bool, bool]
) -> None:
    dane = DaneSposobuWystawienia(
        wylaczenie=wylaczenie,
        wdt_nabywca_z_vat_ue=False,
        dokument_kasowy=DokumentKasowy.NIE,
        stan_ksef=stan,
        ostatni_dzien=ostatni_dzien,
        sprzedaz_2024=Decimal(0),
        wczesniej_poza_ksef=Decimal(0),
        utracone_prawo=False,
        brutto=Decimal(1000),
    )
    wynik = policz(SPOSOB, dane, cechy=JDG, na_dzien=date(2027, 1, 5), przepisy=PRZEPISY)
    assert tuple(wynik.ustalenie(klucz).wartosc for klucz in KLUCZE) == oczekiwane
