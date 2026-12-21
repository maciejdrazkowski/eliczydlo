"""Okno remanentu początkowego: pole daty spisu nie wychodzi poza rok, za który spis jest zapisywany."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate

from eliczydlo.gui.screens.zamkniecia import _RemanentPoczatkowyDialog


def test_pole_daty_spisu_ma_zakres_tylko_roku_remanentu(qtbot):
    dialog = _RemanentPoczatkowyDialog(2026)
    qtbot.addWidget(dialog)

    assert dialog._data_spisu.minimumDate() == QDate(2026, 1, 1)
    assert dialog._data_spisu.maximumDate() == QDate(2026, 12, 31)
    assert dialog._data_spisu.date() == QDate(2026, 1, 1)
