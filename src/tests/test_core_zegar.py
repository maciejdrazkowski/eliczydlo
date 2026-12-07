"""Czas w XML: `DataWytworzeniaJPK` to UTC z końcówką Z, przy zegarze w Europe/Warsaw.

Zima i lato sprawdzamy na obu wejściach: na czasie świadomym strefy
(ZoneInfo) i na czasie naiwnym, który program dostaje z zegara systemu,
gdy proces ma strefę Europe/Warsaw.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.core import zegar

_WARSZAWA = ZoneInfo("Europe/Warsaw")


@pytest.fixture
def strefa_warszawa(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("system bez time.tzset")
    monkeypatch.setenv("TZ", "Europe/Warsaw")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_czas_swiadomy_strefy_zima_przeliczony_na_utc():
    czas = datetime(2026, 1, 15, 12, 0, tzinfo=_WARSZAWA)
    assert zegar.czas_xsd_utc(czas) == "2026-01-15T11:00:00Z"


def test_czas_swiadomy_strefy_lato_przeliczony_na_utc():
    czas = datetime(2026, 7, 15, 12, 0, tzinfo=_WARSZAWA)
    assert zegar.czas_xsd_utc(czas) == "2026-07-15T10:00:00Z"


def test_naiwny_czas_zegara_warszawskiego_zima_to_utc(strefa_warszawa):
    assert zegar.czas_xsd_utc(datetime(2026, 1, 15, 12, 0)) == "2026-01-15T11:00:00Z"


def test_naiwny_czas_zegara_warszawskiego_lato_to_utc(strefa_warszawa):
    assert zegar.czas_xsd_utc(datetime(2026, 7, 15, 12, 0)) == "2026-07-15T10:00:00Z"


def test_teraz_ma_strefe_systemu_i_wskazuje_ten_sam_moment_co_utc(strefa_warszawa):
    teraz = zegar.teraz()
    assert teraz.utcoffset() == datetime.now(_WARSZAWA).utcoffset()
    roznica = teraz.astimezone(timezone.utc) - datetime.now(timezone.utc)
    assert abs(roznica.total_seconds()) < 5
