"""Okno zamknięcia okresu: data zatwierdzenia sprawozdania, zamknięcie bez daty i treść zdań dla użytkownika.

Dialog ma pole daty bez wartości domyślnej i osobne pole zamknięcia bez daty. Dialog nie przyjmuje potwierdzenia,
dopóki wybrane jest dokładnie jedno z nich, a wartości zapisuje w `accept`, zanim wołający po `exec` je odczyta.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QLabel

from eliczydlo.gui.screens import zamkniecia as ekran_modul


def _tekst_okna(okno) -> str:
    return " ".join(etykieta.text() for etykieta in okno.findChildren(QLabel))


def _ostrzezenia(monkeypatch) -> list[str]:
    wywolania: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "warning",
        lambda _okno, _tytul, tekst, *a, **k: wywolania.append(tekst),
    )
    return wywolania


def test_okno_podaje_zdanie_o_zdarzeniach_po_sprawozdaniu(qtbot):
    okno = ekran_modul._PotwierdzZamkniecieOkresuDialog("2026")
    qtbot.addWidget(okno)
    assert "Jeżeli przed zatwierdzeniem, a po sporządzeniu sprawozdania, dowiesz się o zdarzeniu mającym na nie istotny wpływ" in _tekst_okna(okno)
    assert "po zatwierdzeniu trafia do roku, w którym je poznałeś" in _tekst_okna(okno)


def test_okno_zapowiada_zapis_uchwaly_i_termin_krs(qtbot):
    okno = ekran_modul._PotwierdzZamkniecieOkresuDialog("2026")
    qtbot.addWidget(okno)
    tekst = _tekst_okna(okno)
    assert "Jeśli w dzienniku nie ma uchwały za ten rok, program zapisze tę datę jako uchwałę" in tekst
    assert "od niej liczy 15 dni na złożenie sprawozdania w KRS" in tekst


def test_okno_bez_daty_i_bez_wyboru_nie_przyjmuje_potwierdzenia(qtbot, monkeypatch):
    okno = ekran_modul._PotwierdzZamkniecieOkresuDialog("2026")
    qtbot.addWidget(okno)
    ostrzezenia = _ostrzezenia(monkeypatch)
    okno.accept()
    assert len(ostrzezenia) == 1
    assert okno.result() == 0


def test_okno_z_data_i_z_zamknieciem_bez_daty_nie_przyjmuje_potwierdzenia(qtbot, monkeypatch):
    okno = ekran_modul._PotwierdzZamkniecieOkresuDialog("2026")
    qtbot.addWidget(okno)
    okno._pole_zatwierdzenia.setDate(QDate(2027, 2, 1))
    okno._pole_bez_zatwierdzenia.setChecked(True)
    ostrzezenia = _ostrzezenia(monkeypatch)
    okno.accept()
    assert len(ostrzezenia) == 1
    assert okno.result() == 0


def test_okno_z_sama_data_zapisuje_ja_bez_zamkniecia_bez_daty(qtbot):
    okno = ekran_modul._PotwierdzZamkniecieOkresuDialog("2026")
    qtbot.addWidget(okno)
    okno._pole_zatwierdzenia.setDate(QDate(2027, 2, 1))
    okno.accept()
    assert okno.data_zatwierdzenia().isoformat() == "2027-02-01"
    assert okno.bez_zatwierdzenia() is False


def test_okno_z_samym_zamknieciem_bez_daty_zapisuje_wybor(qtbot):
    okno = ekran_modul._PotwierdzZamkniecieOkresuDialog("2026")
    qtbot.addWidget(okno)
    okno._pole_bez_zatwierdzenia.setChecked(True)
    okno.accept()
    assert okno.data_zatwierdzenia() is None
    assert okno.bez_zatwierdzenia() is True
