"""Obniżenie składki zdrowotnej do zaliczki z art. 83 ust. 1 i 2b ustawy o świadczeniach.

Zaliczka hipotetyczna to zaliczka PIT z 31.12.2021 (art. 27 ust. 1 i 1b, art. 32 ust. 1 i 3, art. 41 ust. 1
ustawy o PIT, Dz.U. 2021 poz. 1128). Zaokrąglenie do pełnych złotych z art. 63 § 1 Ordynacji podatkowej.
Wszystkie oczekiwane kwoty policzone ręcznie; dane fikcyjne, PESEL z poprawną cyfrą kontrolną.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from eliczydlo.place import kartoteka, obliczenia
from eliczydlo.podatki import rejestr_regul

MIESIAC = date(2026, 11, 1)
STAWKI = obliczenia.Stawki.z_rejestru(MIESIAC)
PESEL_MEZCZYZNA = "90010100009"  # 1990-01-01
ZAKRES_ETAT = ("emerytalne", "rentowe", "wypadkowe", "chorobowe", "zdrowotne")
ZAKRES_ZLECENIE = ("emerytalne", "rentowe", "wypadkowe", "zdrowotne")
STOPA = Decimal("0.0167")


def _wylicz(**zmiany):
    argumenty = {
        "brutto": Decimal("700.00"),
        "zakres": ZAKRES_ETAT,
        "kup": "podstawowe",
        "pit2": True,
        "stopa_wypadkowa": STOPA,
        "plec": obliczenia.plec_z_pesel(PESEL_MEZCZYZNA),
        "urodzenie": kartoteka.data_urodzenia_z_pesel(PESEL_MEZCZYZNA),
        "pierwszy_dzien": MIESIAC,
        "stawki": STAWKI,
        "wynagrodzenie_chorobowe": Decimal("0"),
        "zasilek_platnika": Decimal("0"),
        "ppk_uczestniczy": False,
        "ppk_przychod": Decimal("0"),
        "obnizenie_art_83": True,
    }
    argumenty.update(zmiany)
    return obliczenia.wylicz(**argumenty)


def test_etat_700_z_pit2_skladka_obnizona_do_zaliczki_16_zl():
    # Składki społeczne: 9,76 % + 1,5 % + 2,45 % z 700 = 95,97. Podstawa zdrowotnej 700 − 95,97 = 604,03,
    # 9 % = 54,36. Podstawa PIT 604,03 → 604 (art. 63 § 1 OP) − KUP 250 = 354.
    # Zaliczka 2021 (pracownik, art. 32 ust. 1 pkt 1): 17 % × 354 = 60,18; PIT-2 odejmuje 1/12 z 525,12 = 43,76
    # (art. 32 ust. 3), 60,18 − 43,76 = 16,42 → 16 zł po zaokrągleniu do złotych (art. 63 § 1).
    # Składka = min(54,36; 16) = 16,00.
    w = _wylicz()
    assert w.podstawa_zdrowotnej == Decimal("604.03")
    assert w.podstawa_pit == Decimal("354")
    assert w.zdrowotna == Decimal("16.00")


def test_etat_700_bez_pit2_zaliczka_60_zl_nie_obniza_skladki():
    # Bez PIT-2 nie ma 1/12: zaliczka 17 % × 354 = 60,18 → 60. Składka 54,36 jest niższa, więc zostaje.
    w = _wylicz(pit2=False)
    assert w.zdrowotna == Decimal("54.36")


def test_etat_700_bez_obnizenia_zostaje_dziewiec_procent():
    # Wyłączona reguła (ryczałt, powołanie, dzieło) zostawia pełne 9 % z art. 81 ust. 1.
    w = _wylicz(obnizenie_art_83=False)
    assert w.zdrowotna == Decimal("54.36")


def test_dochod_ponad_prog_skali_nie_pomniejsza_zaliczki_i_nie_obniza_skladki():
    # Dochód narastająco przed miesiącem 90 000 zł przekracza próg 85 528 zł: cała podstawa 354 zł idzie 32 %
    # (art. 32 ust. 1 pkt 3), bez 1/12. 354 × 32 % = 113,28 → 113 zł > 54,36, więc składka zostaje 54,36.
    w = _wylicz(dochod_narastajaco_przed=Decimal("90000"))
    assert w.zdrowotna == Decimal("54.36")


def test_zaliczka_art_83_w_miesiacu_przekroczenia_progu_nadal_ma_1_12():
    # Miesiąc przekroczenia (art. 32 ust. 1 pkt 2): przed miesiącem 84 528 zł, w miesiącu 1000 zł.
    # 528 × 17 % = 89,76; 472 × 32 % = 151,04; razem 240,80; minus 1/12 (43,76) = 197,04 → 197 zł.
    wynik = obliczenia.zaliczka_art_83(
        Decimal("1000"), art_41=False, pit2=True, dochod_narastajaco_przed=Decimal("84528")
    )
    assert wynik == Decimal("197")


def test_zaliczka_art_83_bez_pit2_17_procent_bez_pomniejszenia():
    # Bez PIT-2: 17 % × 1000 = 170 zł, bez odejmowania 1/12.
    wynik = obliczenia.zaliczka_art_83(
        Decimal("1000"), art_41=False, pit2=False, dochod_narastajaco_przed=Decimal("0")
    )
    assert wynik == Decimal("170")


def test_zlecenie_art_41_17_procent_bez_progu_i_bez_1_12():
    # Art. 41 ust. 1 (zlecenie) i ust. 1b (tylko art. 32 ust. 1f): 17 % od całej podstawy, bez 1/12.
    # Podstawa 250: 17 % = 42,50 → 43 zł (art. 63 § 1: 50 gr i więcej w górę). Nie 0 zł.
    wynik = obliczenia.zaliczka_art_83(
        Decimal("250"), art_41=True, pit2=True, dochod_narastajaco_przed=Decimal("0")
    )
    assert wynik == Decimal("43")


def test_zlecenie_z_kup_20_procent_nie_zmienia_skladki_9_procent():
    # Zlecenie 700 z E/R: składki 9,76 % + 1,5 % = 78,82. Podstawa zdrowotnej 621,18, 9 % = 55,91.
    # KUP 20 % z (700 − 78,82) = 124,24. Podstawa PIT 700 − 78,82 − 124,24 = 496,94 → 497.
    # Zaliczka 17 % × 497 = 84,49 → 84 zł. 84 > 55,91, więc składka zostaje 55,91.
    w = _wylicz(zakres=ZAKRES_ZLECENIE, kup="procent20", pit2=False, obnizenie_art_83=True)
    assert w.podstawa_zdrowotnej == Decimal("621.18")
    assert w.zdrowotna == Decimal("55.91")


def test_ryczalt_nie_podlega_obnizeniu_z_art_83():
    # Art. 83 ust. 3 pkt 6: zlecenie z ryczałtem 12 % liczy składkę z art. 79 i 81, bez zaliczki.
    with pytest.raises(ValueError, match="art. 83"):
        _wylicz(ryczalt=True, zakres=ZAKRES_ZLECENIE, kup="brak", pit2=False)


def test_regula_2021_kwota_zmniejszajaca_i_brak_jej_w_2026():
    assert rejestr_regul.wartosc(rejestr_regul.PIT2021_KWOTA_ZMNIEJSZAJACA_ROCZNA, date(2021, 12, 31)) == Decimal(
        "525.12"
    )
    assert rejestr_regul.wartosc(rejestr_regul.PIT2021_PROG, date(2021, 12, 31)) == Decimal("85528")
    assert not rejestr_regul.obowiazuje_klucz(rejestr_regul.PIT2021_PROG, date(2026, 1, 1))
