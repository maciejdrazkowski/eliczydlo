"""Kwota przychodu PIT: wartości z opisu kroku N01-3-4, odmowy z polem i wybór reguły dla form przychodu."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.pit import reguly, reguly_kwota_przychodu
from eliczydlo.moduly.pit.dane_kwota_przychodu import DaneKwotyPrzychodu
from eliczydlo.moduly.pit.reguly_kwota_przychodu import KWOTA_PRZYCHODU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import DOPUSZCZALNE, Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.podstawa import Przepisy
from eliczydlo.silnik.slad import Obliczenie
from eliczydlo.silnik.wybor import Stan

# Dzień przychodu po stanie prawnym z 9.01.2025, więc wybór reguły działa bez wyjątku.
DZIEN = date(2026, 3, 10)
JDG_KPIR = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.CZYNNY)
JDG_KPIR_ZWOLNIONA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)

KLUCZE_ZAWSZE = {
    "naleznosc",
    "zwroty",
    "bonifikaty",
    "skonta",
    "naleznosc_po_zmniejszeniach",
    "vat_nalezny",
    "podatek_innego_panstwa",
    "przychod",
}


@pytest.fixture(scope="module")
def przepisy() -> Przepisy:
    return wczytaj()


def _dane(
    *,
    naleznosc: str = "0",
    zwroty: str = "0",
    bonifikaty: str = "0",
    skonta: str = "0",
    vat: str = "0",
    podatek: str = "0",
) -> DaneKwotyPrzychodu:
    return DaneKwotyPrzychodu(
        naleznosc=Decimal(naleznosc),
        zwroty=Decimal(zwroty),
        bonifikaty=Decimal(bonifikaty),
        skonta=Decimal(skonta),
        vat_nalezny=Decimal(vat),
        podatek_innego_panstwa=Decimal(podatek),
    )


def _licz(przepisy: Przepisy, dane: DaneKwotyPrzychodu, cechy: Cechy = JDG_KPIR) -> Obliczenie:
    return policz(KWOTA_PRZYCHODU, dane, cechy=cechy, na_dzien=DZIEN, przepisy=przepisy)


# Sprzedaż 119,00 zł z 19,00 zł podatku niemieckiego w OSS: przyjęty odczyt daje 119,00 zł, drugi 100,00 zł.
def test_podatek_innego_panstwa_zostaje_w_przychodzie_przy_przyjetym_odczycie(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(naleznosc="119", podatek="19"))
    assert wynik.kwota("przychod").wartosc == Decimal("119.00")
    assert wynik.kwota("przychod_bez_podatku_innego_panstwa").wartosc == Decimal("100.00")


# Zwroty, bonifikaty i skonta odejmuje się od należności, a VAT należny od wyniku: 1000 - 100 - 50 - 50 - 150 = 650.
def test_zmniejszenia_i_vat_odejmowane_od_naleznosci(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(naleznosc="1000", zwroty="100", bonifikaty="50", skonta="50", vat="150"))
    assert wynik.kwota("naleznosc_po_zmniejszeniach").wartosc == Decimal("800.00")
    assert wynik.kwota("przychod").wartosc == Decimal("650.00")
    assert wynik.wyniki == ("przychod",)


# Bez podatku innego państwa nie ma klucza `przychod_bez_podatku_innego_panstwa`, a pozostałe klucze są zawsze.
def test_klucze_zawsze_a_przychod_bez_podatku_tylko_gdy_podatek(przepisy: Przepisy) -> None:
    bez_podatku = _licz(przepisy, _dane(naleznosc="119"))
    assert {kwota.klucz for kwota in bez_podatku.kwoty} == KLUCZE_ZAWSZE
    z_podatkiem = _licz(przepisy, _dane(naleznosc="119", podatek="19"))
    assert {kwota.klucz for kwota in z_podatkiem.kwoty} == KLUCZE_ZAWSZE | {"przychod_bez_podatku_innego_panstwa"}


# Podatek równy przychodowi nie jest większy od niego, więc przychód bez podatku wychodzi zero, bez odmowy.
def test_podatek_rowny_przychodowi_przechodzi_do_zera(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(naleznosc="119", podatek="119"))
    assert wynik.kwota("przychod").wartosc == Decimal("119.00")
    assert wynik.kwota("przychod_bez_podatku_innego_panstwa").wartosc == Decimal("0.00")


# Firma zwolniona bez VAT należnego liczy przychód jak zwykle.
def test_zwolniona_bez_vat_nalezny_przechodzi(przepisy: Przepisy) -> None:
    wynik = _licz(przepisy, _dane(naleznosc="100"), cechy=JDG_KPIR_ZWOLNIONA)
    assert wynik.kwota("przychod").wartosc == Decimal("100.00")


@pytest.mark.parametrize(
    ("cechy", "dane", "kod", "pole"),
    [
        (JDG_KPIR_ZWOLNIONA, _dane(naleznosc="100", vat="10"), "pit.przychod_vat_zwolniony", "vat_nalezny"),
        (JDG_KPIR, _dane(naleznosc="100", zwroty="150"), "pit.przychod_ujemny", "naleznosc"),
        (JDG_KPIR, _dane(naleznosc="100", vat="120"), "pit.przychod_ujemny", "naleznosc"),
        (JDG_KPIR, _dane(naleznosc="119", podatek="120"), "pit.podatek_obcy_ponad_przychod", "podatek_innego_panstwa"),
    ],
)
def test_odmowy_wskazuja_kod_i_pole(
    przepisy: Przepisy, cechy: Cechy, dane: DaneKwotyPrzychodu, kod: str, pole: str
) -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, dane, cechy=cechy)
    assert blad.value.kod == kod
    assert blad.value.pole == pole


# Każde pole nieujemne: ujemna kwota odmawia i wskazuje swoje pole, zanim reguła cokolwiek policzy.
@pytest.mark.parametrize(
    "pole", ["naleznosc", "zwroty", "bonifikaty", "skonta", "vat_nalezny", "podatek_innego_panstwa"]
)
def test_ujemna_kwota_odmawia_z_polem(przepisy: Przepisy, pole: str) -> None:
    dane = replace(_dane(naleznosc="100"), **{pole: Decimal("-1")})
    with pytest.raises(Odmowa) as blad:
        _licz(przepisy, dane)
    assert blad.value.kod == "pit.kwota_ujemna"
    assert blad.value.pole == pole


# Dla jednoosobowej działalności i spółki cywilnej reguła liczy, a spółka z o.o. dostaje odmowę o podatku osoby.
@pytest.mark.parametrize("cechy", DOPUSZCZALNE)
def test_wybor_liczy_dla_jdg_i_spolki_cywilnej(cechy: Cechy) -> None:
    dostepnosc = KWOTA_PRZYCHODU.dostepnosc(cechy, DZIEN)
    if cechy.forma is Forma.SPOLKA_ZOO:
        assert dostepnosc.stan is Stan.NIE_DOTYCZY
        assert dostepnosc.odmowa is not None
        assert dostepnosc.odmowa.kod == "pit.podatnik_nie_osoba"
    else:
        assert dostepnosc.stan is Stan.LICZY


# Kody odmów tej reguły są w rejestrze modułu, a `pit.kwota_ujemna` jest w rejestrze przez regułę przychodu.
def test_kody_odmow_sa_w_rejestrze() -> None:
    kody = (
        "pit.przychod_vat_zwolniony",
        "pit.przychod_ujemny",
        "pit.podatek_obcy_ponad_przychod",
    )
    for kod in kody:
        assert kod in reguly_kwota_przychodu.KODY_ODMOW
        assert kod in reguly.KODY_ODMOW
    assert "pit.kwota_ujemna" in reguly.KODY_ODMOW
