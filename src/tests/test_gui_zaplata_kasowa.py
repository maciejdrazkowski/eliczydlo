"""Dialog zapłaty na metodzie kasowej (okno faktur sprzedaży i zakupów): pola bez wartości domyślnych.

Dialog zbiera dzień i kwotę; zapis robi usługa `uslugi.vat_kasowy`. Zatwierdzenie bez dnia zostaje
w dialogu, bo program nie zgaduje daty zapłaty (reguła 5).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QMessageBox  # noqa: E402

from eliczydlo.gui.dialogi_vat_kasowy import ZaplataKasowaDialog  # noqa: E402


def _dialog(qtbot) -> ZaplataKasowaDialog:
    dialog = ZaplataKasowaDialog("Zapłata na metodzie kasowej", "FV/2027/1", "Wpisz dzień i kwotę.")
    qtbot.addWidget(dialog)
    return dialog


def test_dialog_zaplaty_kasowej_nie_ma_wartosci_domyslnych(qtbot):
    assert _dialog(qtbot).zaplata() == (None, "")


def test_zatwierdzenie_bez_dnia_nie_zamyka_dialogu(qtbot, monkeypatch):
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _okno, _tytul, tekst: ostrzezenia.append(tekst))
    dialog = _dialog(qtbot)
    dialog._kwota.setText("4000,00")

    dialog._zatwierdz()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia == ["Podaj dzień zapłaty."]
    assert dialog.zaplata() == (None, "4000,00")
