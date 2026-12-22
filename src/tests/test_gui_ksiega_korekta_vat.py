"""Okno KPiR: „Korekta VAT po utracie zwolnienia” pyta przed zapisem i woła sygnał z rokiem.

Zapis robi `okno_glowne` przez `polecenia.korekta_vat_po_utracie`, tę samą funkcję co CLI
i strona. Tu sprawdzamy potwierdzenie i sygnał, który do niej prowadzi.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.screens import ksiega as ekran_modul  # noqa: E402
from eliczydlo.gui.screens.ksiega import EkranKsiega  # noqa: E402


def _ekran(qtbot) -> EkranKsiega:
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    ekran.ustaw_wiersze(2026, ())
    return ekran


def test_bez_zaladowanego_roku_nie_emituje_sygnalu(qtbot, monkeypatch):
    ekran = EkranKsiega()
    qtbot.addWidget(ekran)
    emisje: list[int] = []
    ekran.korekta_vat_zadana.connect(emisje.append)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "question", lambda *a, **k: ekran_modul.QMessageBox.StandardButton.Yes
    )

    ekran._zadaj_korekte_vat()

    assert emisje == []


def test_potwierdzona_korekta_emituje_sygnal_z_rokiem(qtbot, monkeypatch):
    ekran = _ekran(qtbot)
    emisje: list[int] = []
    ekran.korekta_vat_zadana.connect(emisje.append)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "question", lambda *a, **k: ekran_modul.QMessageBox.StandardButton.Yes
    )

    ekran._zadaj_korekte_vat()

    assert emisje == [2026]


def test_odrzucone_potwierdzenie_nie_emituje_sygnalu(qtbot, monkeypatch):
    ekran = _ekran(qtbot)
    emisje: list[int] = []
    ekran.korekta_vat_zadana.connect(emisje.append)
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "question", lambda *a, **k: ekran_modul.QMessageBox.StandardButton.No
    )

    ekran._zadaj_korekte_vat()

    assert emisje == []


def test_przycisk_korekty_jest_na_pasku(qtbot):
    ekran = _ekran(qtbot)
    assert ekran._przycisk_korekta_vat.text().startswith("Korekta VAT po utracie zwolnienia")
    assert "zmniejszy koszty roku, do którego należy ten miesiąc" in ekran._przycisk_korekta_vat.toolTip()
    assert ekran._przycisk_korekta_vat.isEnabled() is True
