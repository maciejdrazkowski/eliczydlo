"""Chwila starej bazy w zapisie UTC: wartości wpisane ręcznie, nie liczone kodem."""

import pytest

from eliczydlo.przeniesienie.chwila import na_utc
from eliczydlo.silnik.odmowa import Odmowa


def test_na_utc_z_migracja_daje_utc_z_milisekundami() -> None:
    assert na_utc("2026-10-05 08:30:00", "0267") == "2026-10-05T08:30:00.000Z"


def test_na_utc_bez_migracji_to_odmowa() -> None:
    with pytest.raises(Odmowa):
        na_utc("2026-10-05 08:30:00", None)


def test_na_utc_pusta_migracja_to_odmowa() -> None:
    with pytest.raises(Odmowa):
        na_utc("2026-10-05 08:30:00", "")
