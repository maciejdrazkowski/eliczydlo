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


def test_fep_liczy_sie_od_podstawy_w_limicie_er():
    # Art. 36 ust. 3: podstawa E i R po limicie z art. 19 ust. 1 u.s.u.s. Brutto 10 000 przy pozostałym limicie E i R
    # 3000 zł: 3000 × 1,5 % = 45,00 zł. Bez limitu wyszłoby 10 000 × 1,5 % = 150,00 zł.
    w = _wylicz(brutto=Decimal("10000.00"), fep_aktywny=True, limit_er=Decimal("3000.00"))
    assert w.fep == Decimal("45.00")


def test_fep_po_wyczerpaniu_limitu_er_jest_zero():
    # Limit 0 (30-krotność już wyczerpana): podstawa E i R zero, więc FEP zero, mimo że znacznik jest.
    w = _wylicz(brutto=Decimal("10000.00"), fep_aktywny=True, limit_er=Decimal("0"))
    assert w.fep == Decimal("0")


def test_znacznik_pokrywa_miesiac_w_calosci_albo_tylko_czesciowo():
    pierwszy, ostatni = date(2026, 11, 1), date(2026, 11, 30)
    caly = fep.ZnacznikFep(1, date(2026, 10, 1), "praca pod ziemią", date(2026, 11, 30))
    assert fep.obejmuje_dni(caly, pierwszy, ostatni) is True
    assert fep.obejmuje_wszystkie_dni(caly, pierwszy, ostatni) is True

    od_w_polowie = fep.ZnacznikFep(1, date(2026, 11, 15), "praca pod ziemią")
    assert fep.obejmuje_dni(od_w_polowie, pierwszy, ostatni) is True
    assert fep.obejmuje_wszystkie_dni(od_w_polowie, pierwszy, ostatni) is False

    do_w_polowie = fep.ZnacznikFep(1, date(2026, 10, 1), "praca pod ziemią", date(2026, 11, 15))
    assert fep.obejmuje_dni(do_w_polowie, pierwszy, ostatni) is True
    assert fep.obejmuje_wszystkie_dni(do_w_polowie, pierwszy, ostatni) is False


def test_znacznik_poza_miesiacem_nie_obejmuje_go():
    pierwszy, ostatni = date(2026, 11, 1), date(2026, 11, 30)
    od_grudnia = fep.ZnacznikFep(1, date(2026, 12, 1), "praca pod ziemią")
    assert fep.obejmuje_dni(od_grudnia, pierwszy, ostatni) is False
    do_pazdziernika = fep.ZnacznikFep(1, date(2026, 9, 1), "praca pod ziemią", date(2026, 10, 31))
    assert fep.obejmuje_dni(do_pazdziernika, pierwszy, ostatni) is False
