"""Przykłady stawki przychodu ryczałtu, S1 do S20. Oczekiwane wartości są z tabeli przykładów, nie z kodu."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.moduly.ryczalt.dane import Punkt, ZrodloPrzychodu
from eliczydlo.moduly.ryczalt.dane_stawki import DaneStawki
from eliczydlo.moduly.ryczalt.reguly_stawki import STAWKA_PRZYCHODU
from eliczydlo.przepisy.zbior import wczytaj
from eliczydlo.silnik.firma import Cechy, Forma, Ksiega, Opodatkowanie, StatusVat
from eliczydlo.silnik.licz import policz
from eliczydlo.silnik.odmowa import Odmowa
from eliczydlo.silnik.slad import Obliczenie

PRZEPISY = wczytaj()

# Domyślne cechy przykładów: JDG na ryczałcie, ewidencja ryczałtu, VAT zwolniony.
JDG_RYCZALT = Cechy(Forma.JDG, Ksiega.EWIDENCJA_RYCZALTU, Opodatkowanie.RYCZALT, StatusVat.ZWOLNIONY)
JDG_KPIR_SKALA = Cechy(Forma.JDG, Ksiega.KPIR, Opodatkowanie.SKALA, StatusVat.ZWOLNIONY)
NAJEM = ZrodloPrzychodu.NAJEM_PRYWATNY


def _dane(
    punkt: Punkt,
    przychod: str,
    *,
    zrodlo: ZrodloPrzychodu = ZrodloPrzychodu.DZIALALNOSC,
    wczesniej: str | None = None,
    powiazany: bool | None = None,
    malzonkowie: bool = False,
) -> DaneStawki:
    return DaneStawki(
        punkt=punkt,
        zrodlo=zrodlo,
        przychod=Decimal(przychod),
        wczesniej_punkt4=None if wczesniej is None else Decimal(wczesniej),
        powiazany=powiazany,
        limit_malzonkow=malzonkowie,
    )


def _licz(dane: DaneStawki, dzien: date, cechy: Cechy = JDG_RYCZALT) -> Obliczenie:
    return policz(STAWKA_PRZYCHODU, dane, cechy=cechy, na_dzien=dzien, przepisy=PRZEPISY)


def test_s1_punkt_2a_stawka_14_procent_bez_nadwyzki() -> None:
    o = _licz(_dane(Punkt.P2A, "10000"), date(2027, 3, 15))
    assert o.kwota("stawka").wartosc == Decimal("0.14")
    assert o.kwota("przychod_podstawowy").wartosc == Decimal("10000")
    assert o.kwota("przychod_nadwyzka").wartosc == Decimal("0")


def test_s2_punkt_4_nadwyzka_po_12_5_procent() -> None:
    o = _licz(_dane(Punkt.P4, "10000", wczesniej="95000", powiazany=False), date(2027, 6, 15))
    assert o.kwota("przychod_podstawowy").wartosc == Decimal("5000")
    assert o.kwota("stawka").wartosc == Decimal("0.085")
    assert o.kwota("przychod_nadwyzka").wartosc == Decimal("5000")
    assert o.kwota("stawka_nadwyzki").wartosc == Decimal("0.125")


def test_s3_punkt_4_razem_przy_granicy_limitu() -> None:
    przypadki = (("9999", "99999", "0"), ("10000", "100000", "0"), ("10001", "100001", "1"))
    for przychod, razem, ponad in przypadki:
        o = _licz(_dane(Punkt.P4, przychod, wczesniej="90000"), date(2026, 6, 15))
        assert o.kwota("narastajaco").wartosc == Decimal(razem)
        assert o.kwota("przychod_nadwyzka").wartosc == Decimal(ponad)


def test_s4_punkt_4_ponad_limit_i_do_limitu_przy_granicy() -> None:
    przypadki = (("99999", "999", "1"), ("100000", "1000", "0"), ("100001", "1000", "0"))
    for wczesniej, ponad, do_limitu in przypadki:
        o = _licz(_dane(Punkt.P4, "1000", wczesniej=wczesniej), date(2026, 6, 15))
        assert o.kwota("przychod_nadwyzka").wartosc == Decimal(ponad)
        assert o.kwota("przychod_podstawowy").wartosc == Decimal(do_limitu)


def test_s5_nadwyzka_od_podmiotu_powiazanego_2026_i_2027() -> None:
    o_2026 = _licz(_dane(Punkt.P4, "1000", wczesniej="100000", powiazany=True), date(2026, 12, 31))
    assert o_2026.kwota("stawka_nadwyzki").wartosc == Decimal("0.125")
    o_2027 = _licz(_dane(Punkt.P4, "1000", wczesniej="100000", powiazany=True), date(2027, 1, 1))
    assert o_2027.kwota("stawka_nadwyzki").wartosc == Decimal("0.15")


def test_s6_punkt_1b_przed_2027_odmawia_a_od_2027_daje_17_procent() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P1B, "1000", powiazany=True), date(2026, 12, 31))
    assert blad.value.kod == "przepisy.nie_obowiazuje"
    o = _licz(_dane(Punkt.P1B, "1000", powiazany=True), date(2027, 1, 1))
    assert o.kwota("stawka").wartosc == Decimal("0.17")


def test_s7_najem_malzonkow_limit_200_000() -> None:
    o = _licz(
        _dane(Punkt.P4, "10000", zrodlo=NAJEM, wczesniej="195000", malzonkowie=True),
        date(2026, 6, 15),
    )
    assert o.kwota("przychod_podstawowy").wartosc == Decimal("5000")
    assert o.kwota("stawka").wartosc == Decimal("0.085")
    assert o.kwota("przychod_nadwyzka").wartosc == Decimal("5000")
    assert o.kwota("stawka_nadwyzki").wartosc == Decimal("0.125")


def test_s8_nadwyzka_od_2027_bez_oznaczenia_powiazania_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P4, "1000", wczesniej="100000"), date(2027, 1, 1))
    assert blad.value.kod == "ryczalt.brak_powiazania"
    assert blad.value.pole == "powiazany"


def test_s9_pkwiu_obowiazuje_do_2028_i_potem_odmawia() -> None:
    o = _licz(_dane(Punkt.P5, "100"), date(2028, 12, 31))
    assert o.kwota("stawka").wartosc == Decimal("0.085")
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P5, "100"), date(2029, 1, 1))
    assert blad.value.kod == "ryczalt.pkwiu_wygasla"
    assert blad.value.pole == "punkt"


def test_s10_pkwiu_na_granicy_2025_i_2026() -> None:
    for dzien in (date(2025, 12, 31), date(2026, 1, 1)):
        o = _licz(_dane(Punkt.P5, "100"), dzien)
        assert o.kwota("stawka").wartosc == Decimal("0.085")


def test_s11_punkt_1_17_procent_na_granicy_2026_i_2027() -> None:
    for dzien in (date(2026, 12, 31), date(2027, 1, 1)):
        o = _licz(_dane(Punkt.P1, "100"), dzien)
        assert o.kwota("stawka").wartosc == Decimal("0.17")


def test_s12_stawki_punktow_na_100_zl() -> None:
    przypadki = (
        (Punkt.P2, "0.15"),
        (Punkt.P2B, "0.12"),
        (Punkt.P3, "0.10"),
        (Punkt.P6, "0.055"),
        (Punkt.P7, "0.03"),
        (Punkt.P8, "0.02"),
        (Punkt.ZBYCIE_PRAW, "0.10"),
    )
    for punkt, stawka in przypadki:
        o = _licz(_dane(punkt, "100"), date(2026, 6, 15))
        assert o.kwota("stawka").wartosc == Decimal(stawka)


def test_s13_najem_powiazany_nadwyzka_15_procent_a_nie_17() -> None:
    o = _licz(
        _dane(Punkt.P4, "50000", zrodlo=NAJEM, wczesniej="100000", powiazany=True),
        date(2027, 6, 15),
    )
    assert o.kwota("przychod_nadwyzka").wartosc == Decimal("50000")
    assert o.kwota("stawka_nadwyzki").wartosc == Decimal("0.15")


def test_s14_zerowy_przychod_odmawia_kwota_niedodatnia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P2, "0"), date(2026, 6, 15))
    assert blad.value.kod == "ryczalt.kwota_niedodatnia"
    assert blad.value.pole == "przychod"


def test_s15_najem_w_punkcie_5_odmawia_najem_zly_punkt() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P5, "1000", zrodlo=NAJEM), date(2026, 6, 15))
    assert blad.value.kod == "ryczalt.najem_zly_punkt"
    assert blad.value.pole == "punkt"


def test_s16_limit_malzonkow_przy_dzialalnosci_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P4, "1000", wczesniej="0", malzonkowie=True), date(2026, 6, 15))
    assert blad.value.kod == "ryczalt.limit_malzonkow_nie_dotyczy"
    assert blad.value.pole == "limit_malzonkow"


def test_s17_punkt_4_bez_sumy_wczesniejszej_odmawia() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P4, "1000"), date(2026, 6, 15))
    assert blad.value.kod == "ryczalt.brak_sumy_punktu4"
    assert blad.value.pole == "wczesniej_punkt4"


def test_s18_najem_przy_skali_8_5_procent() -> None:
    o = _licz(_dane(Punkt.P4, "2000", zrodlo=NAJEM, wczesniej="0"), date(2026, 6, 15), JDG_KPIR_SKALA)
    assert o.kwota("przychod_podstawowy").wartosc == Decimal("2000")
    assert o.kwota("stawka").wartosc == Decimal("0.085")


def test_s19_dzialalnosc_przy_skali_odmawia_tylko_najem() -> None:
    with pytest.raises(Odmowa) as blad:
        _licz(_dane(Punkt.P4, "2000", wczesniej="0"), date(2026, 6, 15), JDG_KPIR_SKALA)
    assert blad.value.kod == "ryczalt.tylko_najem"
    assert blad.value.pole == "zrodlo"


def test_s20_najstarszy_okres_punkt_5_8_5_procent() -> None:
    o = _licz(_dane(Punkt.P5, "1000"), date(2025, 1, 31))
    assert o.kwota("stawka").wartosc == Decimal("0.085")
