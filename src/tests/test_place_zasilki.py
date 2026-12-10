"""Zasiłek chorobowy płatnika: wymiar, kwota i odmowy (`eliczydlo.place.zasilki`).

Przepisy: ustawa zasiłkowa, jednolity tekst Dz.U. 2026 poz. 854, art. 3 pkt 3-4,
art. 11 ust. 1 i 5, art. 36 ust. 1 i 3, art. 38 ust. 1, art. 45 ust. 1,
art. 61 ust. 1 pkt 1-2 i ust. 2. Każda liczba oczekiwana policzona ręcznie
w komentarzu przy teście, niezależnie od kodu.

Dane fikcyjne; minimalne wynagrodzenie 4806,00 zł to wartość użyta tylko w teście.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.place import zasilki as z

D = Decimal


def test_wynagrodzenie_po_skladkach_to_przychod_art_3_pkt_3():
    # art. 3 pkt 3: 5000,00 − emerytalne 488,00 (9,76 %) − rentowe 75,00 (1,5 %)
    # − chorobowe 122,50 (2,45 %) = 4314,50.
    wynik = z.wynagrodzenie_do_podstawy(D("5000.00"), D("488.00"), D("75.00"), D("122.50"))
    assert wynik == D("4314.50")


def test_wynagrodzenie_po_skladkach_nie_moze_byc_ujemne():
    with pytest.raises(NieprawidloweDaneError, match="większe niż podstawa"):
        z.wynagrodzenie_do_podstawy(D("100.00"), D("50.00"), D("50.00"), D("1.00"))


def test_podstawa_to_srednia_z_dwunastu_miesiecy_art_36_i_38():
    # 6 × 4000,00 + 6 × 5000,00 = 54000,00; 54000,00 / 12 = 4500,00.
    wynagrodzenia = [D("4000.00")] * 6 + [D("5000.00")] * 6
    podstawa = z.podstawa_wymiaru(wynagrodzenia, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True)
    assert podstawa == D("4500.00")


def test_dolna_granica_art_45_przy_pelnym_wymiarze():
    # 4806,00 × (1 − 0,1371) = 4806,00 × 0,8629 = 4147,0974 → 4147,10.
    # Średnia 4000,00 jest niższa, więc podstawa to 4147,10.
    wynagrodzenia = [D("4000.00")] * 12
    podstawa = z.podstawa_wymiaru(wynagrodzenia, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True)
    assert podstawa == D("4147.10")


def test_bez_dolnej_granicy_przy_niepelnym_wymiarze():
    # art. 45 ust. 1 dotyczy wyłącznie pełnego wymiaru: przy niepełnym zostaje średnia 4000,00.
    wynagrodzenia = [D("4000.00")] * 12
    podstawa = z.podstawa_wymiaru(wynagrodzenia, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=False)
    assert podstawa == D("4000.00")


def test_odmowa_gdy_brak_dwunastu_miesiecy():
    # art. 36 ust. 1: 12 miesięcy. Przy 11 wpisach program nie dzieli przez 11 ani nie uzupełnia.
    with pytest.raises(NieprawidloweDaneError, match="12 pełnych miesięcy"):
        z.podstawa_wymiaru([D("4000.00")] * 11, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True)


def test_odmowa_gdy_w_miesiacu_brak_wynagrodzenia():
    # art. 38 ust. 2-3 wymagają uzupełnień, których program nie robi.
    wynagrodzenia = [D("4000.00")] * 11 + [D("0")]
    with pytest.raises(NieprawidloweDaneError, match="art. 38 ust. 2-3"):
        z.podstawa_wymiaru(wynagrodzenia, minimalne_wynagrodzenie=D("4806.00"), pelny_wymiar=True)


def test_kwota_pelnego_miesiaca_to_80_procent_podstawy_art_11():
    # art. 11 ust. 5: 30 dni to miesiąc. 4314,50 / 30 × 30 × 0,8 = 3451,60.
    assert z.kwota_zasilku(D("4314.50"), 30, z.STOPA_ZASILKU_PODSTAWOWA) == D("3451.60")


def test_kwota_za_trzy_dni_art_36_ust_3():
    # Dzień = 4314,50 / 30. Trzy dni: 4314,50 × 3 × 0,8 / 30 = 10354,80 / 30 = 345,16.
    assert z.kwota_zasilku(D("4314.50"), 3, z.STOPA_ZASILKU_PODSTAWOWA) == D("345.16")


def test_zasilek_wypadkowy_314_to_pelna_podstawa_art_9_ust_1_ustawy_wypadkowej():
    # Ustawa wypadkowa art. 9 ust. 1: 100% podstawy. Trzy dni: 4314,50 × 3 × 1,00 / 30 = 431,45.
    # Pełny miesiąc 30 dni: 4314,50 × 30 × 1,00 / 30 = 4314,50.
    assert z.kwota_zasilku(D("4314.50"), 3, z.STOPA_ZASILKU_WYPADKOWEGO) == D("431.45")
    assert z.kwota_zasilku(D("4314.50"), 30, z.STOPA_ZASILKU_WYPADKOWEGO) == D("4314.50")


def test_zaokraglenie_do_grosza_polowkowe_w_gore():
    # 1000,00 × 1 × 0,8 / 30 = 26,6666… → 26,67.
    assert z.kwota_zasilku(D("1000.00"), 1, z.STOPA_ZASILKU_PODSTAWOWA) == D("26.67")


@pytest.mark.parametrize("dni", [0, 31])
def test_odmowa_liczby_dni_poza_przedzialem(dni):
    # art. 11 ust. 5: miesiąc to 30 dni, więc 31 dni zasiłkowych nie istnieje.
    with pytest.raises(NieprawidloweDaneError, match="1-30"):
        z.kwota_zasilku(D("4314.50"), dni, z.STOPA_ZASILKU_PODSTAWOWA)


def test_dni_zasilkowe_okresu_w_miesiacu_art_11_ust_4_i_5():
    # 2026-11-02..04 to trzy dni. Pełny 31-dniowy październik (1–31) to 30 dni zasiłkowych.
    assert z.liczba_dni_zasilkowych(date(2026, 11, 2), date(2026, 11, 4)) == 3
    assert z.liczba_dni_zasilkowych(date(2026, 10, 1), date(2026, 10, 31)) == 30
    assert z.liczba_dni_zasilkowych(date(2026, 10, 31), date(2026, 10, 31)) == 1


def test_dni_zasilkowe_odwrotny_okres_odmawia():
    with pytest.raises(NieprawidloweDaneError, match="przed jego początkiem"):
        z.liczba_dni_zasilkowych(date(2026, 11, 4), date(2026, 11, 2))


def test_wynagrodzenie_platnika_v02_0_1_procent_zaokraglone_do_grosza_jak_w_dra():
    # § 1 rozporządzenia MPiPS z 14.12.1998 (Dz.U. 1998 nr 153 poz. 1005): 0,1 % kwoty prawidłowo wypłaconych
    # świadczeń. Ręcznie: 345,16 × 0,001 = 0,34516 → 0,35; 447,20 × 0,001 = 0,4472 → 0,45;
    # 5,00 × 0,001 = 0,005, połówka zaokrąglona w górę do 0,01 (jak każda kwota DRA).
    assert z.wynagrodzenie_platnika_od_zasilkow(D("345.16")) == D("0.35")
    assert z.wynagrodzenie_platnika_od_zasilkow(D("447.20")) == D("0.45")
    assert z.wynagrodzenie_platnika_od_zasilkow(D("5.00")) == D("0.01")


def test_wynagrodzenie_platnika_bez_zasilkow_jest_zero():
    assert z.wynagrodzenie_platnika_od_zasilkow(D("0")) == D("0.00")


def test_wynagrodzenie_platnika_odmawia_ujemnej_kwoty():
    with pytest.raises(NieprawidloweDaneError, match="ujemna"):
        z.wynagrodzenie_platnika_od_zasilkow(D("-1"))


def test_odmowa_zerowej_podstawy():
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        z.kwota_zasilku(D("0"), 3, z.STOPA_ZASILKU_PODSTAWOWA)


def test_prog_art_61_przy_dwudziestu_ubezpieczonych_zasilek_wyplaca_zus():
    # art. 61 ust. 1 pkt 1: płatnik wypłaca przy powyżej 20; przy 20 już nie.
    assert z.platnik_wyplaca_zasilki(20) is False
    assert z.platnik_wyplaca_zasilki(1) is False


def test_prog_art_61_przy_dwudziestu_jeden_platnik_wyplaca():
    assert z.platnik_wyplaca_zasilki(21) is True


def test_zero_nie_ustala_progu_liczbe_daje_kartoteka_art_61_ust_2():
    # Zero to brak liczby, nie wynik „ZUS wypłaca”: liczy ją usługa z kartoteki.
    with pytest.raises(NieprawidloweDaneError, match="dodatnia"):
        z.platnik_wyplaca_zasilki(0)
