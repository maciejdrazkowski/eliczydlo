"""Testy kpir.kolumny: definicje 19 kolumn i reguły sumowania — w tym
pułapka kol. 16 = kol. 14 + kol. 15 (kolumny 12/13 NIE wchodzą do
'Razem wydatki'), zweryfikowana ręcznie wprost z objaśnieniami do
Dz.U. 2025 poz. 1299."""

from __future__ import annotations

from decimal import Decimal

import pytest

from eliczydlo.kpir import kolumny


def test_liczba_kolumn_to_19():
    assert len(kolumny.KOLUMNY) == 19
    assert [k.nr for k in kolumny.KOLUMNY] == list(range(1, 20))


def test_kolumna_3_to_numer_ksef():
    assert kolumny.KOLUMNY[2].nazwa == (
        "Numer identyfikujący fakturę wystawioną przy użyciu KSeF"
    )


def test_kolumna_16_to_razem_wydatki():
    assert kolumny.KOLUMNY[15].nazwa == "Razem wydatki"


def test_waliduj_razem_przychod_ok():
    kolumny.waliduj_razem_przychod(Decimal("100"), Decimal("50"), Decimal("150"))


def test_waliduj_razem_przychod_bledna_suma():
    with pytest.raises(ValueError):
        kolumny.waliduj_razem_przychod(Decimal("100"), Decimal("50"), Decimal("999"))


def test_waliduj_razem_wydatki_ok():
    # Ręcznie: kol.16 = kol.14 + kol.15 = 300 + 700 = 1000.
    kolumny.waliduj_razem_wydatki(Decimal("300"), Decimal("700"), Decimal("1000"))


def test_pulapka_kolumna_16_nie_liczy_12_i_13():
    # Ręcznie: gdyby kol.16 błędnie doliczała kol.12/13, suma wyniosłaby
    # 2000(kol12) + 500(kol13) + 300(kol14) + 700(kol15) = 3500.
    # Poprawna wartość kol.16 to WYŁĄCZNIE 300 + 700 = 1000 — 3500 musi
    # zostać odrzucone jako błędne.
    with pytest.raises(ValueError):
        kolumny.waliduj_razem_wydatki(Decimal("300"), Decimal("700"), Decimal("3500"))


def test_koszty_do_dochodu_sumuje_12_13_16_nie_14_15_osobno():
    # Ręcznie: kol.12=2000, kol.13=500, kol.16=1000 (już = kol.14+kol.15)
    # -> koszty do dochodu = 2000 + 500 + 1000 = 3500.
    # (NIE 2000+500+300+700+1000=4500 — to byłoby podwójne liczenie
    # kol.14/15, bo są już wewnątrz kol.16.)
    wynik = kolumny.koszty_do_dochodu(Decimal("2000"), Decimal("500"), Decimal("1000"), Decimal("0"))
    assert wynik == Decimal("3500")


def test_regula_5_do_7_blokuje_wspolistnienie():
    with pytest.raises(ValueError):
        kolumny.waliduj_regule_5_do_7("PL1122003017", "Jan Kowalski", None)


def test_regula_5_do_7_przepuszcza_sam_identyfikator():
    kolumny.waliduj_regule_5_do_7("PL1122003017", None, None)


def test_regula_5_do_7_przepuszcza_sama_nazwe_i_adres():
    kolumny.waliduj_regule_5_do_7(None, "Jan Kowalski", "ul. Testowa 1")
