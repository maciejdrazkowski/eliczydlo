"""Widełki kar skarbowych i sankcje VAT z minimalnego wynagrodzenia i stawek z rejestru.

Rachunki ręczne. Minimalne wynagrodzenie: 4 806 zł w 2026 r., 4 950 zł w 2027 r. (rejestr reguł).
2026: 1/10 = 480,60 zł; 5 × = 24 030,00 zł; 1/3 = 1 602,00 zł.
2027: 1/10 = 495,00 zł; 5 × = 24 750,00 zł; 1/3 = 1 650,00 zł.
Sankcje VAT z art. 112b: 30 % z zaniżenia 8 000 zł = 2 400 zł; 20 % = 1 600 zł; 15 % = 1 200 zł.
Podwyższona stawka: próg 25 % z należnej 90 000 zł = 22 500 zł; próg 5 × 4 806 zł = 24 030 zł.
Zaniżenie 30 000 zł przekracza oba progi. Zaniżenie 24 000 zł przekracza 25 %, ale nie 24 030 zł.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eliczydlo.podatki import kary_skarbowe as ks


def test_widelki_kary_2026_z_minimalnego_wynagrodzenia_z_2026():
    assert ks.widelki_kary(date(2026, 11, 25)) == ks.WidelkiKary(
        grzywna_od=Decimal("480.60"),
        mandat_do=Decimal("24030.00"),
        prog_wykroczenia=Decimal("24030.00"),
        dobrowolnie_wykroczenie_od=Decimal("480.60"),
        dobrowolnie_przestepstwo_od=Decimal("1602.00"),
    )


def test_widelki_kary_2027_z_minimalnego_wynagrodzenia_z_2027():
    assert ks.widelki_kary(date(2027, 1, 25)) == ks.WidelkiKary(
        grzywna_od=Decimal("495.00"),
        mandat_do=Decimal("24750.00"),
        prog_wykroczenia=Decimal("24750.00"),
        dobrowolnie_wykroczenie_od=Decimal("495.00"),
        dobrowolnie_przestepstwo_od=Decimal("1650.00"),
    )


def test_najwyzsza_sankcja_vat_trzy_warianty_dla_zanizenia_8000():
    dzien = date(2026, 11, 25)

    assert ks.najwyzsza_sankcja_vat(Decimal("8000"), "bez_korekty", dzien) == Decimal("2400")
    assert ks.najwyzsza_sankcja_vat(Decimal("8000"), "po_kontroli", dzien) == Decimal("1600")
    assert ks.najwyzsza_sankcja_vat(Decimal("8000"), "celno_skarbowa", dzien) == Decimal("1200")


def test_podwyzszona_stawka_tylko_gdy_zanizenie_przekracza_oba_progi():
    dzien = date(2026, 12, 28)

    assert ks.czy_podwyzszona_stawka_vat(Decimal("30000"), Decimal("90000"), dzien) is True
    assert ks.czy_podwyzszona_stawka_vat(Decimal("24000"), Decimal("90000"), dzien) is False
