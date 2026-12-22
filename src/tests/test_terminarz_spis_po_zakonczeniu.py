"""Spis z natury i jego wycena przy zakończeniu działalności (terminarz, roczne terminy KPiR).

Ręcznie: spis na 31.12 roku rozpoczętego 1.12.2026 to 31.12.2026, a jego wycena to 14.01.2027.
Zakończenie w trakcie 2027 roku nie kasuje spisu z 31.12.2026, bo ten dzień wypada przed zakończeniem.
"""

from __future__ import annotations

from datetime import date

from eliczydlo.terminarz.model import roczne_kpir


def test_zakonczenie_30_06_2027_zostawia_spis_i_wycene_z_31_12_2026():
    # Bez poprawki lista nieprzesuwalna była pusta, więc ten test jest czerwony.
    _, nieprzesuwane = roczne_kpir(
        date(2026, 12, 1), jpk_za_rok=None, forma_zeznania=None, po_zakonczeniu=date(2027, 6, 30)
    )
    assert [d for d, _ in nieprzesuwane] == [date(2026, 12, 31), date(2027, 1, 14)]


def test_zakonczenie_8_01_2027_zostawia_wycene_spisu_z_31_12_2026():
    # Zakończenie po 31.12.2026 nie usuwa spisu tego dnia: jego wycena (14.01.2027) dalej obowiązuje.
    _, nieprzesuwane = roczne_kpir(
        date(2026, 12, 1), jpk_za_rok=None, forma_zeznania=None, po_zakonczeniu=date(2027, 1, 8)
    )
    assert [d for d, _ in nieprzesuwane] == [date(2026, 12, 31), date(2027, 1, 14)]
