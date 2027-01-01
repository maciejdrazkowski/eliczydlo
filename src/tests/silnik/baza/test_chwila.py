"""Chwila zapisu w bazie: UTC z końcówką Z, także na przełomie roku w Warszawie."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from eliczydlo.silnik.baza.chwila import chwila_utc

WARSZAWA = ZoneInfo("Europe/Warsaw")


def test_nowy_rok_w_warszawie_to_31_grudnia_2330_utc() -> None:
    # Zima w Warszawie to UTC+1: 1 stycznia 2027 o 00:30 to 31 grudnia 2026 o 23:30 UTC.
    assert chwila_utc(datetime(2027, 1, 1, 0, 30, tzinfo=WARSZAWA)) == "2026-12-31T23:30:00.000Z"


def test_sylwester_w_warszawie_przed_polnoca_zostaje_w_tym_roku_utc() -> None:
    assert chwila_utc(datetime(2026, 12, 31, 23, 59, tzinfo=WARSZAWA)) == "2026-12-31T22:59:00.000Z"


def test_lato_w_warszawie_to_utc_plus_dwa() -> None:
    # Lato w Warszawie to UTC+2: 1 lipca 12:00 to 10:00 UTC.
    assert chwila_utc(datetime(2026, 7, 1, 12, 0, tzinfo=WARSZAWA)) == "2026-07-01T10:00:00.000Z"


def test_milisekundy_zostaja_w_zapisie() -> None:
    chwila = datetime(2027, 1, 1, 0, 0, 0, 123000, tzinfo=WARSZAWA)
    assert chwila_utc(chwila) == "2026-12-31T23:00:00.123Z"


def test_chwila_bez_strefy_jest_bledem_programu() -> None:
    with pytest.raises(ValueError, match="musi mieć strefę"):
        chwila_utc(datetime(2027, 1, 1, 0, 30))
