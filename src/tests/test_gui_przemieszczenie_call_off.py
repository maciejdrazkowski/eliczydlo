"""Okno przemieszczeń i call-off: etykiety punktów z ustawy i dialog zdarzeń wysyłki. Bez PySide6
plik się pomija. Dialog niczego nie wysyła: zbiera napisy dla tej samej funkcji co CLI i strona."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from eliczydlo.gui import dialogi_ksef  # noqa: E402
from eliczydlo.rejestr_vat.przemieszczenia import OPISY_PUNKTOW_WYLACZEN  # noqa: E402


def test_punkty_wylaczen_sa_z_tresci_ustawy():
    opisy = dict(OPISY_PUNKTOW_WYLACZEN)

    # Pkt 6 to wycena i prace, nie wymiana; pkt 8 to czasowe u\u017cywanie do 24 miesi\u0119cy z zwolnieniem z cła.
    assert opisy["6"] == "Pkt 6: wycena albo prace na towarze"
    assert "do 24 miesięcy" in opisy["8"]
    assert "zwolnienie z cła" in opisy["8"]
    assert "w celu świadczenia usług" in opisy["7"]


def test_dialog_zdarzenia_wysylki_startuje_bez_wartosci_domyslnych(qtbot):
    dialog = dialogi_ksef.CallOffZdarzenieDialog()
    qtbot.addWidget(dialog)

    assert dialog.parametry() == {"rodzaj": "", "id": "", "data": "", "wartosc": "", "powod": ""}
