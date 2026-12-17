"""`kursy.nbp.przelicz_na_zlote`: jedna reguła przeliczenia netto na złote dla odbioru z KSeF,
uzupełnienia kursu i dekretu zakupu.

Liczby policzone ręcznie: 100,00 EUR × 4,3100 = 431,00 zł. Połowa grosza idzie w górę:
0,01 zł × 0,5 = 0,005 zł, czyli 0,01 zł po zaokrągleniu do grosza."""

from __future__ import annotations

from decimal import Decimal

from eliczydlo.kursy import nbp


def test_netto_w_euro_przeliczone_kursem_do_grosza():
    assert nbp.przelicz_na_zlote(Decimal("100.00"), Decimal("4.3100")) == Decimal("431.00")


def test_polowa_grosza_zaokragla_w_gore():
    assert nbp.przelicz_na_zlote(Decimal("0.01"), Decimal("0.5")) == Decimal("0.01")
