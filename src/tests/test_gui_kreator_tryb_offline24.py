"""Kreator faktury w oknie: wybór trybu wystawienia online albo offline24 (art. 106nda ust. 1-2 ustawy o VAT).

Wybrany tryb okno przekazuje do `polecenia.wystaw_fakture` tak samo jak CLI `--tryb`. Test sprawdza
samo odczytanie wyboru z kontrolki, którą kreator buduje przy starcie, na prawdziwym QComboBox
z danymi `online`/`offline`, jak w kreatorze. Wiring do wywołania adaptera pokrywa test wystawienia."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox

from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog


def test_wybor_offline24_daje_tryb_offline_a_domyslnie_online(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItem("online (wysyłka od razu)", "online")
    combo.addItem("offline24 (dosyłka do następnego dnia roboczego)", "offline")
    okno = SimpleNamespace(_combo_tryb_wystawienia=combo)

    assert KreatorFakturyDialog._tryb_wystawienia(okno) == "online"

    combo.setCurrentIndex(1)

    assert KreatorFakturyDialog._tryb_wystawienia(okno) == "offline"
