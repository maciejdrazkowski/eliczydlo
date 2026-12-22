"""Okno remanentu początkowego: pole daty spisu przyjmuje rok remanentu i 31.12 roku poprzedniego."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate

from eliczydlo.gui.screens.zamkniecia import _RemanentPoczatkowyDialog


def test_pole_daty_spisu_ma_zakres_roku_remanentu_i_31_grudnia_poprzedniego(qtbot):
    dialog = _RemanentPoczatkowyDialog(2026)
    qtbot.addWidget(dialog)

    assert dialog._data_spisu.minimumDate() == QDate(2025, 12, 31)
    assert dialog._data_spisu.maximumDate() == QDate(2026, 12, 31)
    assert dialog._data_spisu.date() == QDate(2026, 1, 1)
