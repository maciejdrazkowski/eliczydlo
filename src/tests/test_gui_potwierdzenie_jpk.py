"""Potwierdzenie wysyłki JPK: tryb autoryzacji zapisany w `accept`.

Odczyt pola po `exec` musi iść z wartości zapisanej w `accept`, bo `exec` usuwa okno (`WA_DeleteOnClose`).
Prawdziwego `exec` w tym środowisku testowym nie da się użyć: zwraca Rejected, zanim ruszy pętla zdarzeń,
więc ścieżkę przez `exec` pokrywają testy okien atrapą, która wywołuje `accept`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from decimal import Decimal

from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog
from eliczydlo.jpk.dane import DaneOkresuJPK


def test_accept_zapamietuje_tryb_autoryzacji(qtbot):
    dane = DaneOkresuJPK(okres="2026-10", sprzedaz=(), zakup=(), p_39_nadwyzka_z_poprzedniej=Decimal("0"))
    okno = PotwierdzenieWysylkiJPKDialog("2026-10", dane, "test", forma_prawna="jdg", rodzaj="JPK_V7M")
    qtbot.addWidget(okno)
    okno.accept()
    assert okno.tryb_autoryzacji() == "dane_autoryzujace"
