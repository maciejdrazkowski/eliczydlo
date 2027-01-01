from datetime import UTC, date, datetime

import pytest

from eliczydlo.silnik.zegar import Zegar


def test_zegar_2330_utc_31_grudnia_daje_dzis_1_stycznia() -> None:
    zegar = Zegar(datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
    assert zegar.dzis() == date(2027, 1, 1)


def test_zegar_2330_utc_31_grudnia_daje_teraz_0030_w_warszawie_z_plus_jeden() -> None:
    teraz = Zegar(datetime(2026, 12, 31, 23, 30, tzinfo=UTC)).teraz()
    assert teraz.strftime("%Y-%m-%d %H:%M %z") == "2027-01-01 00:30 +0100"


def test_zegar_bez_strefy_odmawia() -> None:
    with pytest.raises(ValueError):
        Zegar(datetime(2026, 12, 31, 23, 30))
