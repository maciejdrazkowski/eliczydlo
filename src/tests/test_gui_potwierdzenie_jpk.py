"""Potwierdzenie wysyłki JPK: tryb autoryzacji zapisany w `accept`.

`exec` usuwa okno (`WA_DeleteOnClose`), więc odczyt pola po `exec` musi iść z wartości zapisanej w `accept`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from decimal import Decimal

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog

from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog
from eliczydlo.jpk.dane import DaneOkresuJPK


def _okno(qtbot) -> PotwierdzenieWysylkiJPKDialog:
    dane = DaneOkresuJPK(okres="2026-10", sprzedaz=(), zakup=(), p_39_nadwyzka_z_poprzedniej=Decimal("0"))
    okno = PotwierdzenieWysylkiJPKDialog("2026-10", dane, "test", forma_prawna="jdg", rodzaj="JPK_V7M")
    qtbot.addWidget(okno)
    return okno


def test_accept_zapamietuje_tryb_autoryzacji(qtbot):
    okno = _okno(qtbot)
    okno.accept()
    assert okno.tryb_autoryzacji() == "dane_autoryzujace"


def test_prawdziwy_exec_diagnostyka_timera(qtbot):
    """Diagnostyka: czy klik zaplanowany przed `exec` dociera do pętli i co widzi okno w tym momencie."""
    okno = _okno(qtbot)
    stan: list[str] = []

    def _klik() -> None:
        stan.append(f"widoczne={okno.isVisible()} modalne={okno.isModal()}")
        okno.przycisk_potwierdz.click()
        stan.append(f"po_kliku_wynik={okno.result()}")

    QTimer.singleShot(0, _klik)
    wynik = okno.exec()
    assert stan, f"timer nie odpalił się w pętli exec; wynik={wynik!r}"
    assert stan[0].startswith("widoczne=True"), stan
    assert wynik == QDialog.DialogCode.Accepted, (wynik, stan)
    assert okno.tryb_autoryzacji() == "dane_autoryzujace"
