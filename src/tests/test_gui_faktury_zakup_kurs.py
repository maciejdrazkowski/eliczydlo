"""Okno Faktury zakupu: przycisk „Uzupełnij kurs” dla faktury w walucie bez kursu NBP (K2.3).

Okno zapisuje kurs przez `polecenia.uzupelnij_kurs_zakupu`, tę samą funkcję co `kurs uzupelnij`
i strona. Dowód to wiersz w bazie po kliknięciu, a nie stan przycisku sam w sobie.
Liczba policzona ręcznie: 1000,00 EUR netto po kursie 4,31 to 4310,00 zł.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QDialogButtonBox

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


def test_okno_pokazuje_zrodlo_kursu_i_kurs_vat_z_tabela(qtbot, watek_gotowy, monkeypatch):
    """Kurs PIT był już w fakturze (`zapisany`), więc okno go tak nazywa, a nie „wpisany ręcznie”. Kurs VAT z tabeli
    B pokazuje się z tabelą, tak jak w CLI. Liczby ręcznie: 1000,00 EUR × 4,31 = 4310,00 zł netto dla KPiR."""
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, waluta="EUR")
    komunikaty: list[str] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *argumenty: komunikaty.append(argumenty[2]))

    ekran._pokaz_wynik_kursu(
        SimpleNamespace(
            numer_faktury="EUR-1",
            kurs=Decimal("4.31"),
            tabela="173/A/NBP/2026",
            zrodlo="zapisany",
            data_publikacji=None,
            netto_pln=Decimal("4310.00"),
            kurs_vat=Decimal("4.30"),
            tabela_vat="173/B/NBP/2026",
            data_publikacji_vat=None,
            poprawiono_pit=False,
            poprawiono_vat=False,
        )
    )

    assert komunikaty == [
        "Uzupełniono kurs faktury EUR-1: 4.31 (zapisany wcześniej, tabela 173/A/NBP/2026).\n"
        "Netto w złotych dla KPiR: 4310.00 zł.\n"
        "Kurs VAT (art. 31a ustawy o VAT): 4.30 (wpisany ręcznie, tabela 173/B/NBP/2026)."
    ]


def _ok(dialog):
    return dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok)


def test_dialog_poprawia_pit_gdy_brakuje_jeszcze_kursu_vat(qtbot):
    """Kurs PIT 4,31 zapisany, a kursu VAT z innego dnia brakuje. Ręczny PIT ma być dostępny, bo to poprawka kursu
    PIT, a nie kolejny wpis. Przed poprawką pola PIT były wyłączone, więc tej poprawki nie dało się wpisać w oknie."""
    wiersz = SimpleNamespace(
        numer_faktury="EUR-S", waluta="EUR", kurs_nbp="4,31", kurs_do_poprawy=True, potrzebuje_kursu=True
    )
    dialog = dialogi_ksef_modul.UzupelnijKursZakupuDialog(wiersz)
    qtbot.addWidget(dialog)

    assert dialog.z_nbp()
    dialog._reczny.setChecked(True)
    assert dialog._pole_kurs.isEnabled()
    dialog._pole_kurs.setText("4,20")
    dialog._pole_tabela.setText("174/A/NBP/2026")

    assert dialog.kurs() == "4,20"
    assert _ok(dialog).isEnabled()


def test_dialog_poprawy_bez_nbp_i_z_przyciskiem_popraw(qtbot):
    """Gdy nic innego nie brakuje, dialog ma tylko poprawkę ręczną: tytuł i przycisk „Popraw”, bez trybu z NBP."""
    wiersz = SimpleNamespace(
        numer_faktury="EUR-S2", waluta="EUR", kurs_nbp="4,31", kurs_do_poprawy=True, potrzebuje_kursu=False
    )
    dialog = dialogi_ksef_modul.UzupelnijKursZakupuDialog(wiersz)
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == "Popraw kurs"
    assert _ok(dialog).text() == "Popraw"
    assert not dialog.z_nbp()


def test_dialog_poprawy_przyjmuje_sam_kurs_vat_gdy_pit_zapisany(qtbot):
    """Poprawa samego kursu VAT przy zapisanym PIT: sam VAT z tabelą wystarcza, PIT zostaje. CLI przyjmuje to samo."""
    wiersz = SimpleNamespace(
        numer_faktury="EUR-S3", waluta="EUR", kurs_nbp="4,31", kurs_do_poprawy=True, potrzebuje_kursu=False
    )
    dialog = dialogi_ksef_modul.UzupelnijKursZakupuDialog(wiersz)
    qtbot.addWidget(dialog)

    dialog._pole_kurs_vat.setText("4,30")
    dialog._pole_tabela_vat.setText("173/B/NBP/2026")

    assert dialog.kurs() == ""
    assert dialog.kurs_vat() == "4,30"
    assert _ok(dialog).isEnabled()
