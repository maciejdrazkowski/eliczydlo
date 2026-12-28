"""Rok podatków lokalnych idzie za rokiem nagłówka. Zmiana roku zdejmuje wynik poprzedniego, a odczyt
zleca dopiero `odswiez` (okno woła go na widocznym ekranie albo przy wejściu)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens.podatki_lokalne import EkranPodatkiLokalne  # noqa: E402
from tests.test_gui_vat_ue import watek_gotowy  # noqa: F401,E402


def test_ustaw_okres_przestawia_rok_zdejmuje_wynik_i_nie_czyta(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranPodatkiLokalne(cfg, watek)
    qtbot.addWidget(ekran)
    odczyty: list[int] = []
    ekran.odswiez_stan = lambda: odczyty.append(1)  # type: ignore[method-assign]
    ekran._wynik.setPlainText("wynik poprzedniego roku")

    ekran.ustaw_okres("2027-01")

    assert ekran._rok.value() == 2027
    assert ekran._wynik.toPlainText() == ""
    assert odczyty == []

    ekran.odswiez()
    assert odczyty == [1]
