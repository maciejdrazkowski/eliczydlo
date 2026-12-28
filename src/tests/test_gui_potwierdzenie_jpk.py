"""Potwierdzenie wysyłki JPK: tryb autoryzacji po prawdziwym `exec`.

`exec` usuwa okno (`WA_DeleteOnClose`), więc odczyt pola po `exec` musi iść z wartości zapisanej w `accept`.
Test idzie przez prawdziwy `QDialog.exec` z zaplanowanym kliknięciem, bez atrapy.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog

from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog
from eliczydlo.jpk.dane import DaneOkresuJPK


def _okno(qtbot) -> PotwierdzenieWysylkiJPKDialog:
    dane = DaneOkresuJPK(okres="2026-10", sprzedaz=(), zakup=(), p_39_nadwyzka_z_poprzedniej=None)
    okno = PotwierdzenieWysylkiJPKDialog("2026-10", dane, "test", forma_prawna="jdg", rodzaj="JPK_V7M")
    qtbot.addWidget(okno)
    return okno


def test_tryb_autoryzacji_czytany_po_exec_jest_zapamietany(qtbot):
    okno = _okno(qtbot)
    QTimer.singleShot(0, okno.przycisk_potwierdz.click)
    wynik = okno.exec()
    assert wynik == QDialog.DialogCode.Accepted
    # Okno zostało usunięte przez `exec`: wartość idzie z `accept`, nie z widgetu.
    assert okno.tryb_autoryzacji() == "dane_autoryzujace"

