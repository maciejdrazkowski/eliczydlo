"""Ekran „Kartoteki — Postępowania podatkowe": wpis kontroli startuje bez rodzaju i bez podatku.

Wpis zapisuje się dopiero po wyborze obu pól, a przycisk OK jest wyłączony, dopóki któreś z nich jest puste.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialogButtonBox

from eliczydlo.gui.screens.postepowania_podatkowe import _PostepowanieDialog


def test_swiezy_wpis_nie_ma_domyslnego_rodzaju_ani_podatku(qtbot):
    """Nowy wpis nie ma wybranego podatku ani rodzaju. Wartości `None` idą do zapisu jako brak wyboru,
    więc program nie zapisuje wpisu z podatkiem VAT, którego użytkownik nie wybrał."""
    dialog = _PostepowanieDialog()
    qtbot.addWidget(dialog)
    assert dialog._podatek.currentData() is None
    assert dialog._rodzaj.currentData() is None
    assert dialog.wartosci()["podatek"] is None
    assert dialog.wartosci()["rodzaj"] is None


def test_ok_wlacza_sie_dopiero_po_wyborze_rodzaju_i_podatku(qtbot):
    """Bez rodzaju albo bez podatku OK jest wyłączony. Po wyborze obu pól OK się włącza i wartości trafiają do zapisu."""
    dialog = _PostepowanieDialog()
    qtbot.addWidget(dialog)
    przycisk_ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
    assert not przycisk_ok.isEnabled()
    dialog._rodzaj.setCurrentIndex(0)
    assert not przycisk_ok.isEnabled()
    dialog._podatek.setCurrentIndex(0)
    assert przycisk_ok.isEnabled()
    assert dialog.wartosci()["rodzaj"] == "kontrola"
    assert dialog.wartosci()["podatek"] == "VAT"
