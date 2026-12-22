"""Formularze okna „Sprawozdanie finansowe": zatrudnienie, podpis i rodzaj zarządu.

Dialogi niczego nie liczą. Test sprawdza to, co użytkownik wpisał (napisy trafiają do
usługi bez zmian) i to, że puste pola nie zamykają dialogu. Wynik zapisu w bazie sprawdzają
testy usług i strony (`test_web_sprawozdanie_formularze.py`), bo ten sam adapter.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox, QLineEdit, QMessageBox, QPlainTextEdit  # noqa: E402

from eliczydlo.gui import dialogi_sprawozdanie  # noqa: E402
from eliczydlo.klienci.polecenia import ZARZADY_PODPISU  # noqa: E402


def test_zatrudnienie_zwraca_wpisane_napisy(qtbot, monkeypatch) -> None:
    dialog = dialogi_sprawozdanie.ZatrudnienieDialog()
    qtbot.addWidget(dialog)
    dialog.findChild(QLineEdit, "zatrudnienie_etaty").setText("12,5")
    dialog.findChild(QLineEdit, "zatrudnienie_oswiadczyl").setText("Testowy Kierownik")
    dialog.findChild(QLineEdit, "zatrudnienie_dzien").setText("2027-01-20")
    assert dialog.wartosci() == ("12,5", "Testowy Kierownik", "2027-01-20")


def test_zatrudnienie_z_pustym_polem_nie_zamyka_dialogu(qtbot, monkeypatch) -> None:
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: ostrzezenia.append(args[2]))
    dialog = dialogi_sprawozdanie.ZatrudnienieDialog()
    qtbot.addWidget(dialog)
    dialog.findChild(QLineEdit, "zatrudnienie_etaty").setText("3")
    dialog.accept()
    assert ostrzezenia and "Składa oświadczenie" in ostrzezenia[0]
    assert dialog.result() != 1


def test_zatrudnienie_wraca_z_zapisanymi_wartosciami(qtbot) -> None:
    # Odmowa usługi zamyka dialog przed sprawdzeniem: po ponownym otwarciu pola mają
    # wartości, które użytkownik wpisał, a nie puste pola.
    dialog = dialogi_sprawozdanie.ZatrudnienieDialog(
        zapisane={"etaty": "12,5", "oswiadczyl": "Testowy Kierownik", "dzien": "2027-01-20"}
    )
    qtbot.addWidget(dialog)
    assert dialog.wartosci() == ("12,5", "Testowy Kierownik", "2027-01-20")


def test_podpis_oddaje_rodzaj_zarzadu_jako_wartosc_z_usługi(qtbot) -> None:
    dialog = dialogi_sprawozdanie.PodpisDialog()
    qtbot.addWidget(dialog)
    zarzad = dialog.findChild(QComboBox, "podpis_zarzad")
    assert [zarzad.itemData(i) for i in range(zarzad.count())] == list(ZARZADY_PODPISU)
    zarzad.setCurrentIndex(ZARZADY_PODPISU.index("wieloosobowy"))
    dialog.findChild(QLineEdit, "podpis_podpisal").setText("Testowy Prezes")
    dialog.findChild(QLineEdit, "podpis_dzien").setText("2027-03-15")
    dialog.findChild(QLineEdit, "podpis_dzialalnosc_dzien").setText("")
    dialog.findChild(QLineEdit, "podpis_badanie_firma").setText("Audyt Testowy sp. z o.o.")
    dialog.findChild(QLineEdit, "podpis_badanie_umowa_dzien").setText("2027-02-01")
    dialog.findChild(QPlainTextEdit, "podpis_czlonkowie").setPlainText("Jan Kowalski: oswiadczenie")
    # Wszystkie siedem kluczy: to ten słownik czyta usługa przez `**dialog.wartosci()`.
    assert dialog.wartosci() == {
        "podpisal": "Testowy Prezes",
        "dzien": "2027-03-15",
        "dzialalnosc_dzien": "",
        "badanie_firma": "Audyt Testowy sp. z o.o.",
        "badanie_umowa_dzien": "2027-02-01",
        "zarzad": "wieloosobowy",
        "czlonkowie_tekst": "Jan Kowalski: oswiadczenie",
    }


def test_podpis_wraca_z_zapisanymi_polami(qtbot) -> None:
    # Zapisany podpis otwiera dialog ze wszystkimi polami, a nie tylko z częścią z nich.
    zapisane = {
        "podpisal": "Testowy Prezes",
        "dzien": "2027-03-15",
        "dzialalnosc_dzien": "2027-03-10",
        "badanie_firma": "Audyt Testowy sp. z o.o.",
        "badanie_umowa_dzien": "2027-02-01",
        "zarzad": "wieloosobowy",
        "czlonkowie_tekst": "Jan Kowalski: oswiadczenie",
    }
    dialog = dialogi_sprawozdanie.PodpisDialog(zapisane=zapisane)
    qtbot.addWidget(dialog)
    assert dialog.wartosci() == zapisane


def test_teksty_oddaja_napisy_bez_zmian_i_pusta_informacja_nie_zamyka(qtbot, monkeypatch) -> None:
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: ostrzezenia.append(args[2]))
    dialog = dialogi_sprawozdanie.TekstySprawozdaniaDialog()
    qtbot.addWidget(dialog)
    dialog.findChild(QPlainTextEdit, "teksty_uproszczenia").setPlainText("Nie stosowano uproszczeń.")
    dialog.findChild(QPlainTextEdit, "teksty_informacja_dodatkowa").setPlainText("")
    dialog.accept()
    assert ostrzezenia and "Informacja dodatkowa" in ostrzezenia[0]
    assert dialog.result() != 1

    dialog.findChild(QComboBox, "teksty_kontynuacja").setCurrentIndex(1)
    dialog.findChild(QComboBox, "teksty_zagrozenie").setCurrentIndex(2)
    dialog.findChild(QPlainTextEdit, "teksty_zagrozenie_opis").setPlainText("Strata za dwa lata.")
    dialog.findChild(QPlainTextEdit, "teksty_informacja_dodatkowa").setPlainText("Brak zdarzeń.")
    wartosci = dialog.wartosci()
    assert wartosci["zagrozenie"] == "tak"
    assert wartosci["zagrozenie_opis"] == "Strata za dwa lata."
    assert wartosci["kontynuacja"] == "tak"
