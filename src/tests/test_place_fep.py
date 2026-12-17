"""Składka na Fundusz Emerytur Pomostowych (art. 36 ust. 1 ustawy o emeryturach pomostowych, t.j. Dz.U. 2024 poz. 1696).

Stopa 1,5 % podstawy emerytalnej i rentowej po limicie (art. 36 ust. 2-3), koszt płatnika (art. 36 ust. 4).
Wartości liczone ręcznie: 8000 × 1,5 % = 120,00 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.place import fep
from tests.test_place_obliczenia import _wylicz


def test_fep_od_podstawy_8000_wynosi_120_zl_na_liscie():
    # Pracownik w szczególnych warunkach (znacznik FEP), brutto 8000 zł: 8000 × 1,5 % = 120,00 zł.
    w = _wylicz(brutto=Decimal("8000.00"), fep_aktywny=True)
    assert w.fep == Decimal("120.00")


def test_fep_wchodzi_do_kosztu_pracodawcy_a_nie_do_netto():
    # FEP to koszt płatnika (art. 36 ust. 4): koszt rośnie o 120,00, netto i zaliczka zostają.
    z = _wylicz(brutto=Decimal("8000.00"), fep_aktywny=True)
    bez = _wylicz(brutto=Decimal("8000.00"))
    assert z.koszt_pracodawcy - bez.koszt_pracodawcy == Decimal("120.00")
    assert (z.netto, z.zaliczka) == (bez.netto, bez.zaliczka)


def test_pracownik_bez_znacznika_nie_ma_fep():
    # Brak znacznika w kartotece: składki FEP nie ma, nie ma też domyślnej stawki.
    w = _wylicz(brutto=Decimal("8000.00"))
    assert w.fep == Decimal("0")


def test_znacznik_od_dnia_liczy_caly_miesiac_w_ktorym_dzien_przypada():
    ostatni = date(2026, 11, 30)
    assert fep.aktywny_w_miesiacu(None, ostatni) is False
    assert fep.aktywny_w_miesiacu(fep.ZnacznikFep(1, date(2026, 11, 15), "praca pod ziemią"), ostatni) is True
    assert fep.aktywny_w_miesiacu(fep.ZnacznikFep(1, date(2026, 12, 1), "praca pod ziemią"), ostatni) is False
