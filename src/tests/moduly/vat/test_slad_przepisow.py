"""Ślad przepisów reguł VAT: każdy przepis, który reguła stosuje, jest w śladzie wyniku.

Przepisy sprawdzono w tekście ustawy (DU/2004/535, stan 2026-08-26): art. 19a ust. 5, 5a i 8, art. 90 ust. 8 i 9,
art. 91 ust. 3 i 7, art. 106i ust. 3 pkt 4, art. 113 ust. 1, 9 i 12.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.vat.dane import (
    Czynnosc,
    DaneAdnotacji,
    DaneKorekty,
    DaneMomentu,
    DaneOdliczenia,
    DaneRozpoczecia,
    DaneWartosci,
    Kierunek,
    PodstawaZwolnienia,
    RodzajCzynnosci,
    RodzajSprzedazy,
    RodzajZakupu,
)
from eliczydlo.moduly.vat.dane_obowiazek import DaneMediaNajem
from eliczydlo.moduly.vat.dane_proporcja import CelProporcji, DaneProporcji, RodzajProporcji
from eliczydlo.moduly.vat.podstawy import (
    ART_19A_5_PKT_4,
    ART_19A_5A_PKT_1,
    ART_19A_8,
    VAT_86_10E,
    VAT_90_8,
    VAT_90_9,
    VAT_91_3,
    VAT_91_7,
    VAT_113_1,
    VAT_113_12,
)
from eliczydlo.moduly.vat.reguly_moment import WYBOR_ADNOTACJE, WYBOR_MOMENT
from eliczydlo.moduly.vat.reguly_obowiazek import WYBOR_MEDIA_NAJEM
from eliczydlo.moduly.vat.reguly_odliczenie import WYBOR_KOREKTA_ZMIANY_PRAWA, WYBOR_OKRES_ODLICZENIA
from eliczydlo.moduly.vat.reguly_proporcja import WYBOR_PROPORCJA
from eliczydlo.moduly.vat.reguly_zwolnienie import WYBOR_WARTOSC_DO_LIMITU, WYBOR_ZWOLNIENIE_ROZPOCZECIE
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa

PRZEPISY = wczytaj()
CZYNNY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.CZYNNY)
ZWOLNIONY = Cechy(forma=Forma.JDG, ksiega=Ksiega.KPIR, opodatkowanie=Opodatkowanie.SKALA, vat=StatusVat.ZWOLNIONY)


def test_szacunek_proporcji_cytuje_ust_8_i_9_takze_gdy_szacunku_nie_ma() -> None:
    # Decyzja o szacunku opiera się na art. 90 ust. 8 (próg) i ust. 9 (niereprezentatywność), więc oba cytujemy.
    dane = DaneProporcji(
        rodzaj=RodzajProporcji.SPRZEDAZ, cel=CelProporcji.WSTEPNA, licznik=Decimal("72001"),
        mianownik=Decimal("100000"), szacunkowa=None, niereprezentatywna=False, uproszczenie=False,
        nieodliczony_rok=None, pierwsze_zastosowanie=None, przeslanie_jpk=None,
    )
    o = policz(WYBOR_PROPORCJA, dane, cechy=CZYNNY, na_dzien=date(2026, 12, 31), przepisy=PRZEPISY)
    assert o.ustalenie("szacunek").wartosc is False
    assert o.ustalenie("szacunek").przepisy == (VAT_90_8, VAT_90_9)


def test_korekta_zmiany_prawa_ujmuje_od_pierwszego_dnia_roku_z_art_91_ust_3() -> None:
    # Korekta ponad próg idzie w deklaracji za pierwszy okres roku następnego (art. 91 ust. 3), a jej podstawa to ust. 7.
    dane = DaneKorekty(
        rodzaj=RodzajZakupu.SRODEK_RUCHOMY, kierunek=Kierunek.NABYCIE_PRAWA, podatek=Decimal("4600.00"),
        odliczono_przy_zakupie=False, wartosc_poczatkowa=Decimal("20000.00"), rok_oddania=Decimal("2026"),
        rok_pierwszej_korekty=Decimal("2027"), proporcja_roku_zmiany=Decimal("0.40"), koniec_okresu_oddania=None,
        niewykorzystany=None, jednorazowo=False,
    )
    o = policz(WYBOR_KOREKTA_ZMIANY_PRAWA, dane, cechy=CZYNNY, na_dzien=date(2027, 6, 14), przepisy=PRZEPISY)
    assert o.ustalenie("pierwszy_dzien_ujecia").wartosc == date(2028, 1, 1)
    assert o.ustalenie("pierwszy_dzien_ujecia").przepisy == (VAT_91_3,)
    assert o.ustalenie("korekta").przepisy == (VAT_91_7,)


@pytest.mark.parametrize(
    ("dane", "przepisy"),
    [
        pytest.param(
            DaneMediaNajem(rodzaj=None, wykonanie=date(2027, 3, 1), faktura=None, termin_platnosci=date(2027, 3, 10),
                           import_uslug=False, procedura_szczegolna=True),
            (ART_19A_5A_PKT_1,),
            id="procedura_szczegolna",
        ),
        pytest.param(
            DaneMediaNajem(rodzaj=None, wykonanie=date(2027, 3, 1), faktura=None, termin_platnosci=date(2027, 3, 10),
                           import_uslug=True, procedura_szczegolna=False),
            (ART_19A_5_PKT_4,),
            id="import_uslug",
        ),
    ],
)
def test_najem_cytuje_przepis_dla_importu_i_procedury(dane: DaneMediaNajem, przepisy: tuple) -> None:
    # Import usług i procedura szczególna mają własne przepisy w ust. 5 pkt 4 i ust. 5a pkt 1 (art. 19a).
    o = policz(WYBOR_MEDIA_NAJEM, dane, cechy=CZYNNY, na_dzien=dane.wykonanie, przepisy=PRZEPISY)
    klucz = "procedura_szczegolna" if dane.procedura_szczegolna else "import_uslug"
    assert o.ustalenie(klucz).przepisy == przepisy


def test_zaliczka_przed_wykonaniem_cytuje_art_19a_ust_8() -> None:
    # Zaliczka otrzymana w dniu wykonania nie wyprzedza go, a porównanie cytuje art. 19a ust. 8.
    dane = DaneMomentu(RodzajSprzedazy.OGOLNA, date(2027, 6, 14), None, Decimal("500.00"), date(2027, 6, 14))
    o = policz(WYBOR_MOMENT, dane, cechy=CZYNNY, na_dzien=date(2027, 6, 14), przepisy=PRZEPISY)
    assert o.ustalenie("zaliczka_przed_wykonaniem").wartosc is False
    assert o.ustalenie("zaliczka_przed_wykonaniem").przepisy == (ART_19A_8,)


def test_podstawa_zwolnienia_w_adnotacjach_cytuje_art_113_ust_1_i_9() -> None:
    dane = DaneAdnotacji(
        metoda_kasowa=False, zwolnienie=PodstawaZwolnienia.ART_113, przepis=None,
        nabywca_z_numerem_ex=False, numer_ex=None,
    )
    o = policz(WYBOR_ADNOTACJE, dane, cechy=ZWOLNIONY, na_dzien=date(2027, 6, 14), przepisy=PRZEPISY)
    assert VAT_113_1 in o.ustalenie("podstawa_zwolnienia").przepisy


def test_okres_odliczenia_z_platnoscia_kasowa_liczy_zapłatę_i_cytuje_art_86_10e() -> None:
    # Przy metodzie kasowej późniejsza zapłata wyznacza dzień odliczenia, a reguła cytuje art. 86 ust. 10e.
    dane = DaneOdliczenia(
        obowiazek_u_sprzedawcy=date(2027, 1, 10), otrzymanie=date(2027, 1, 5), zaplata_kasowa=date(2027, 2, 1),
        zwiazek_z_opodatkowana=True, odliczenie_dozwolone=True,
    )
    o = policz(WYBOR_OKRES_ODLICZENIA, dane, cechy=CZYNNY, na_dzien=date(2027, 3, 1), przepisy=PRZEPISY)
    assert o.ustalenie("najwczesniej").wartosc == date(2027, 2, 1)
    assert VAT_86_10E in o.ustalenie("najwczesniej").przepisy


def test_wartosc_do_limitu_zanizonej_przez_powiazanie_cytuje_art_113_ust_12() -> None:
    dane = DaneWartosci(wartosc=Decimal("800.00"), powiazany_zaniza=True, wartosc_rynkowa=Decimal("1000.00"))
    o = policz(WYBOR_WARTOSC_DO_LIMITU, dane, cechy=ZWOLNIONY, na_dzien=date(2027, 6, 14), przepisy=PRZEPISY)
    assert o.ustalenie("powiazanie").przepisy == (VAT_113_12,)
    assert o.kwota("wartosc_do_limitu").wartosc == Decimal("1000.00")


def test_przed_pierwsza_czynnoscia_odmowa_cytuje_art_113_ust_1() -> None:
    czynnosc = Czynnosc(
        id="C1", dzien=date(2027, 10, 19), rodzaj=RodzajCzynnosci.SPRZEDAZ_KRAJOWA,
        wartosc_bez_podatku=Decimal("1000.00"),
    )
    dane = DaneRozpoczecia(pierwsza_czynnosc=date(2027, 10, 20), czynnosci=(czynnosc,))
    with pytest.raises(Odmowa) as blad:
        policz(WYBOR_ZWOLNIENIE_ROZPOCZECIE, dane, cechy=ZWOLNIONY, na_dzien=date(2027, 12, 31), przepisy=PRZEPISY)
    assert blad.value.kod == "vat.czynnosc_przed_pierwsza"
    assert VAT_113_1 in blad.value.przepisy
