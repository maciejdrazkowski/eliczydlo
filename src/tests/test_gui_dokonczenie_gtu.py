"""Dokończenie księgowania faktury bez zapisanych oznaczeń GTU: pole kodów musi mieć kod albo zaznaczenie „bez GTU”.

Sam przecinek w polu kodów daje pusty zbiór kodów. To nie jest odpowiedź „bez GTU”, więc okno
odmawia i nie zamyka się z pustym zbiorem. Okno rozstrzyga ta sama funkcja co CLI
(`klienci.polecenia.kody_gtu_z_formularza`). Dane fikcyjne: kod GTU 12 i brak kodu.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui import dialogi_ksef
from eliczydlo.gui.dialogi_ksef import DokonczenieKsiegowaniaDialog


@pytest.fixture
def ostrzezenia(monkeypatch):
    komunikaty: list[tuple[str, str]] = []
    monkeypatch.setattr(
        dialogi_ksef.QMessageBox,
        "warning",
        lambda _rodzic, tytul, tekst, *a, **k: komunikaty.append((tytul, tekst)),
    )
    return komunikaty


def _dialog_z_gtu(qtbot) -> DokonczenieKsiegowaniaDialog:
    dialog = DokonczenieKsiegowaniaDialog("FV/2027/1", termin=False, oznaczenia=True)
    qtbot.addWidget(dialog)
    dialog._combo_tp.setCurrentIndex(2)  # „nie”
    return dialog


def test_sam_przecinek_w_polu_gtu_to_odmowa_bez_zamkniecia(qtbot, ostrzezenia):
    dialog = _dialog_z_gtu(qtbot)
    dialog._gtu.setText(",")

    dialog.accept()

    assert dialog.result() == 0
    assert len(ostrzezenia) == 1
    assert ostrzezenia[0][0] == "Nieprawidłowe GTU"


def test_kod_gtu_w_polu_zamyka_dialog_z_tym_kodem(qtbot, ostrzezenia):
    dialog = _dialog_z_gtu(qtbot)
    dialog._gtu.setText("12")

    dialog.accept()

    assert ostrzezenia == []
    assert dialog.result() == 1
    assert dialog.gtu() == frozenset({"12"})


def test_bez_gtu_zaznaczone_zamyka_dialog_z_pustym_zbiorem(qtbot, ostrzezenia):
    dialog = _dialog_z_gtu(qtbot)
    dialog._bez_gtu.setChecked(True)

    dialog.accept()

    assert ostrzezenia == []
    assert dialog.result() == 1
    assert dialog.gtu() == frozenset()
