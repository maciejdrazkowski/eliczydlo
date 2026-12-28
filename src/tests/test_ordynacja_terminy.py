"""Termin z dnia zdarzenia: `podatki.ordynacja_terminy.termin_od`.

Daty policzone ręcznie: 23.12.2026 to środa, 25.12 i 26.12.2026 to święta (piątek i sobota), 27.12 to niedziela,
28.12.2026 to poniedziałek. 28.02.2027 to niedziela, a 1.03.2027 poniedziałek.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.podatki.ordynacja_terminy import termin_od


@pytest.mark.parametrize(
    ("od", "kwargs", "oczekiwane"),
    [
        (date(2026, 12, 23), {"dni": 7}, date(2026, 12, 30)),
        (date(2026, 12, 11), {"dni": 14}, date(2026, 12, 28)),
        (date(2026, 12, 31), {"miesiace": 2}, date(2027, 3, 1)),
        (date(2025, 3, 14), {"lata": 2, "koniec_roku": True, "roboczy": False}, date(2027, 12, 31)),
    ],
)
def test_termin_od_liczy_i_przesuwa_na_dzien_roboczy(od: date, kwargs: dict, oczekiwane: date):
    assert termin_od(od, **kwargs) == oczekiwane


def test_termin_od_bez_przesuniecia_zostaje_w_sobote():
    # 26.12.2026 to sobota i drugi dzień świąt. Bez `roboczy` wynik zostaje tym dniem.
    assert termin_od(date(2026, 12, 11), dni=15, roboczy=False) == date(2026, 12, 26)
