"""Okno zapłaty faktury VAT RR: tytuł przelewu idzie do usługi bez wartości domyślnej (art. 116 ust. 6 pkt 3)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.gui.dialogi_vat_rr import ZaplataRRDialog


def test_zaplata_rr_przekazuje_tytul_przelewu_bez_wartosci_domyslnej(qtbot):
    okno = ZaplataRRDialog()
    qtbot.addWidget(okno)
    assert okno.parametry()["tytul_przelewu"] is None

    okno._tytul.setText("Zapłata faktury VAT RR/2027/0001 z 15.04.2027")

    assert okno.parametry()["tytul_przelewu"] == "Zapłata faktury VAT RR/2027/0001 z 15.04.2027"
