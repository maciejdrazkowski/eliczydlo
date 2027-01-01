"""Kwoty starej bazy na grosze: wartości wpisane ręcznie."""

import pytest

from eliczydlo.przeniesienie.kwoty import na_gr
from eliczydlo.silnik.odmowa import Odmowa


def test_na_gr_dwa_miejsca_daja_grosze() -> None:
    assert na_gr("1384.62") == 138462


def test_na_gr_jedno_miejsce_dopelnia_do_groszy() -> None:
    assert na_gr("0.10") == 10


def test_na_gr_calkowita_to_zlote_razy_sto() -> None:
    assert na_gr("500") == 50000


def test_na_gr_null_zostaje_null() -> None:
    assert na_gr(None) is None


def test_na_gr_ulamek_grosza_to_kwota_nieczytelna() -> None:
    with pytest.raises(Odmowa) as blad:
        na_gr("1.005")
    assert blad.value.kod == "przeniesienie.kwota_nieczytelna"


def test_na_gr_tekst_to_kwota_nieczytelna() -> None:
    with pytest.raises(Odmowa) as blad:
        na_gr("abc")
    assert blad.value.kod == "przeniesienie.kwota_nieczytelna"


def test_na_gr_zachowuje_znak_kwoty() -> None:
    assert na_gr("-1.00") == -100
