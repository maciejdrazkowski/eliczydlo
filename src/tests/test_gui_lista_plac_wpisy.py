"""Okno „Płace > Lista płac”: trzy dialogi wpisów na roboczej liście (nieobecność 331, ewidencja czasu pracy,
ekwiwalent za urlop) zbierają pola pod nazwy, których oczekują adaptery `klienci/polecenia.py`, i nie zamykają się
bez umowy ani pustego pola. Zapis i odmowy usługi testują testy usługi i strony; tu sprawdzamy kształt wejścia okna.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui.screens import lista_plac as ekran_lista


def _ostrzezenia(monkeypatch) -> list:
    wywolania: list = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *argumenty, **_: wywolania.append(argumenty))
    return wywolania


def test_dialog_nieobecnosci_zbiera_pola_uslugi(qtbot):
    dialog = ekran_lista._DodajNieobecnoscDialog(())
    qtbot.addWidget(dialog)
    dialog._od.setText("2026-11-01")
    dialog._do.setText("2026-11-10")
    dialog._przyczyna.setCurrentIndex(1)
    dialog._czas_pracy.setText("2025-11:tak:0,00")
    assert dialog.dane() == {
        "umowa_id": None,
        "okres_od_tekst": "2026-11-01",
        "okres_do_tekst": "2026-11-10",
        "przyczyna": "brak",
        "czas_pracy_tekst": "2025-11:tak:0,00",
    }


def test_dialog_nieobecnosci_bez_umowy_i_przyczyny_nie_zamyka_sie(qtbot, monkeypatch):
    wywolania = _ostrzezenia(monkeypatch)
    dialog = ekran_lista._DodajNieobecnoscDialog(())
    qtbot.addWidget(dialog)
    dialog._od.setText("2026-11-01")
    dialog._do.setText("2026-11-10")
    dialog._czas_pracy.setText("2025-11:tak:0,00")
    dialog._sprobuj_zaakceptowac()
    assert len(wywolania) == 1
    assert "umowa" in wywolania[0][-1]
    assert "przyczyna" in wywolania[0][-1]
    assert dialog.result() == 0


def test_dialog_ewidencji_zbiera_pola_uslugi(qtbot):
    dialog = ekran_lista._DodajEwidencjeDialog(())
    qtbot.addWidget(dialog)
    dialog._przepracowane.setText("152,00")
    dialog._wymiar.setText("160,00")
    assert dialog.dane() == {
        "umowa_id": None,
        "godziny_przepracowane_tekst": "152,00",
        "godziny_wymiaru_tekst": "160,00",
    }


def test_dialog_ekwiwalentu_zbiera_pola_uslugi(qtbot):
    dialog = ekran_lista._DodajEkwiwalentDialog(())
    qtbot.addWidget(dialog)
    dialog._dni.setText("5")
    dialog._suma.setText("6000,00")
    assert dialog.dane() == {
        "umowa_id": None,
        "dni_tekst": "5",
        "suma_wynagrodzen_tekst": "6000,00",
    }


def test_dialog_ekwiwalentu_podpowiada_sume_miesieczna_bez_liczby_miesiecy(qtbot):
    """Pole sumy chce sumy miesięcznej z § 15-17 (§ 18 ust. 1 pkt 1), a nie sumy z 12 miesięcy."""
    dialog = ekran_lista._DodajEkwiwalentDialog(())
    qtbot.addWidget(dialog)
    assert dialog._suma.placeholderText() == "np. 6000,00, suma miesięcznych wynagrodzeń (§ 15-17)"
    assert "12" not in dialog._suma.placeholderText()


def test_dialog_ekwiwalentu_pusta_suma_nie_zamyka_sie(qtbot, monkeypatch):
    wywolania = _ostrzezenia(monkeypatch)
    dialog = ekran_lista._DodajEkwiwalentDialog(())
    qtbot.addWidget(dialog)
    dialog._dni.setText("5")
    dialog._sprobuj_zaakceptowac()
    assert len(wywolania) == 1
    assert "suma wynagrodzeń" in wywolania[0][-1]
    assert dialog.result() == 0
