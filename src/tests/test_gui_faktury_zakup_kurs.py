"""Okno Faktury zakupu: przycisk „Uzupełnij kurs” dla faktury w walucie bez kursu NBP (K2.3).

Okno zapisuje kurs przez `polecenia.uzupelnij_kurs_zakupu`, tę samą funkcję co `kurs uzupelnij`
i strona. Dowód to wiersz w bazie po kliknięciu, a nie stan przycisku sam w sobie.
Liczba policzona ręcznie: 1000,00 EUR netto po kursie 4,31 to 4310,00 zł.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.gui import dialogi_ksef as dialogi_ksef_modul
from eliczydlo.gui.screens import faktury_zakup as ekran_modul
from eliczydlo.gui.screens.faktury_zakup import EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from tests.test_gui_faktury_zakup import _wstaw_fakture_zakupu, _z_dysku, watek_gotowy  # noqa: F401

_POMOCNICZE = (
    ekran_modul._POL_LISTA,
    ekran_modul._POL_REGULY,
    ekran_modul._POL_PROPOZYCJE_REGUL,
)


def _ekran_z_faktura(qtbot, watek_gotowy, *, waluta: str):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    watek.conn.execute("UPDATE faktura_zakupu SET waluta = ? WHERE id = 1", (waluta,))
    watek.conn.commit()
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    return ekran


def test_przycisk_kurs_aktywny_tylko_dla_faktury_w_walucie_bez_kursu(
    qtbot, watek_gotowy, pomost_zadan
):
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, waluta="EUR")
    with pomost_zadan.czekaj_na(qtbot, *_POMOCNICZE, timeout=5000):
        ekran.odswiez()
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_kurs.isEnabled()


def test_przycisk_kurs_nieaktywny_dla_faktury_w_zlotych(qtbot, watek_gotowy, pomost_zadan):
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, waluta="PLN")
    with pomost_zadan.czekaj_na(qtbot, *_POMOCNICZE, timeout=5000):
        ekran.odswiez()
    ekran._tabela.selectRow(0)
    assert not ekran._przycisk_kurs.isEnabled()


def test_okno_zapisuje_kurs_reczny_przez_usluge(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, waluta="EUR")
    with pomost_zadan.czekaj_na(qtbot, *_POMOCNICZE, timeout=5000):
        ekran.odswiez()
    ekran._tabela.selectRow(0)

    monkeypatch.setattr(
        dialogi_ksef_modul.UzupelnijKursZakupuDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    monkeypatch.setattr(dialogi_ksef_modul.UzupelnijKursZakupuDialog, "z_nbp", lambda self: False)
    monkeypatch.setattr(dialogi_ksef_modul.UzupelnijKursZakupuDialog, "kurs", lambda self: "4,31")
    monkeypatch.setattr(
        dialogi_ksef_modul.UzupelnijKursZakupuDialog, "tabela", lambda self: "173/A/NBP/2026"
    )
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KURS, *_POMOCNICZE, timeout=5000):
        ekran._przycisk_kurs.click()

    def _odczyt(c):
        return c.execute(
            "SELECT kurs_nbp, tabela_nbp, netto_pln FROM faktura_zakupu WHERE id = 1"
        ).fetchone()

    wynik = _z_dysku(tmp_path / "test.db", _odczyt)
    assert tuple(wynik) == ("4,31", "173/A/NBP/2026", "4310.00")
