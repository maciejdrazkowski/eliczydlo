"""Okno Faktury zakupu: „Kurs oryginału korekty” dla korekty w walucie, której faktury pierwotnej program nie zna.

Okno zapisuje kurs przez `polecenia.zapisz_kurs_oryginalu_korekty`, tę samą funkcję co CLI `kurs oryginal-korekty`
i strona. Dowód to wiersz w bazie i wpis w dzienniku po kliknięciu. Odmowa usługi odblokowuje ekran, a przycisk
działa dalej.
Dane: korekta w EUR z 28.12.2026 z prawdziwym XML, którego `NrKSeFFaKorygowanej` program nie zna. Kurs PIT 4,3000
i VAT 4,3100 z tabel 173/A i 173/B NBP z 23.12.2026.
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
from tests.web.dane_faktur import zapisz_xml_korekty

_POMOCNICZE = (
    ekran_modul._POL_LISTA,
    ekran_modul._POL_REGULY,
    ekran_modul._POL_PROPOZYCJE_REGUL,
)

_KLASA = dialogi_ksef_modul.ZapiszKursOryginaluKorektyDialog


def _ekran_z_faktura(qtbot, watek_gotowy, tmp_path, *, waluta: str, rodzaj: str):
    cfg, watek = watek_gotowy
    _wstaw_fakture_zakupu(watek.conn)
    sciezka = zapisz_xml_korekty(tmp_path, "kor-okno", "KSEF-SPOZA-OKNO")
    watek.conn.execute(
        "UPDATE faktura_zakupu SET waluta = ?, rodzaj_faktury = ?, sciezka_xml = ?, data_wystawienia = '2026-12-28' "
        "WHERE id = 1",
        (waluta, rodzaj, sciezka),
    )
    watek.conn.commit()
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZakupu(cfg, watek, stan)
    qtbot.addWidget(ekran)
    return ekran


def _zaznacz(ekran, pomost_zadan, qtbot) -> None:
    with pomost_zadan.czekaj_na(qtbot, *_POMOCNICZE, timeout=5000):
        ekran.odswiez()
    ekran._tabela.selectRow(0)


def _podstaw_dialog(monkeypatch, *, kurs_pit: str, tabela_pit: str = "173/A/NBP/2026") -> None:
    monkeypatch.setattr(_KLASA, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_KLASA, "kurs_pit", lambda self: kurs_pit)
    monkeypatch.setattr(_KLASA, "tabela_pit", lambda self: tabela_pit)
    monkeypatch.setattr(_KLASA, "kurs_vat", lambda self: "4,3100")
    monkeypatch.setattr(_KLASA, "tabela_vat", lambda self: "173/B/NBP/2026")
    monkeypatch.setattr(_KLASA, "data_kursu", lambda self: "2026-12-23")


def test_przycisk_aktywny_tylko_dla_korekty_w_walucie_obcej(qtbot, watek_gotowy, pomost_zadan, tmp_path):
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, tmp_path, waluta="EUR", rodzaj="KOR")
    _zaznacz(ekran, pomost_zadan, qtbot)
    assert ekran._przycisk_kurs_oryginalu.isEnabled()


def test_przycisk_nieaktywny_dla_zwyklej_faktury_w_walucie(qtbot, watek_gotowy, pomost_zadan, tmp_path):
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, tmp_path, waluta="EUR", rodzaj="VAT")
    _zaznacz(ekran, pomost_zadan, qtbot)
    assert not ekran._przycisk_kurs_oryginalu.isEnabled()


def test_przycisk_nieaktywny_dla_korekty_w_zlotych(qtbot, watek_gotowy, pomost_zadan, tmp_path):
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, tmp_path, waluta="PLN", rodzaj="KOR")
    _zaznacz(ekran, pomost_zadan, qtbot)
    assert not ekran._przycisk_kurs_oryginalu.isEnabled()


def test_dialog_nie_zgaduje_pol_i_wlacza_zapis_dopiero_po_piatym(qtbot, watek_gotowy, pomost_zadan, tmp_path):
    """Wszystkie pięć pól startuje pustych, przycisk zapisu jest wyłączony. Po wypełnieniu czterech nadal wyłączony,
    po piątym włączony. Dialog niczego nie podstawia za użytkownika."""
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, tmp_path, waluta="EUR", rodzaj="KOR")
    _zaznacz(ekran, pomost_zadan, qtbot)
    dialog = _KLASA(ekran._zaznaczony_wiersz(), parent=ekran)
    qtbot.addWidget(dialog)

    assert dialog.kurs_pit() == "" and dialog.data_kursu() == ""
    ok = dialog._przyciski.button(dialogi_ksef_modul.QDialogButtonBox.StandardButton.Ok)
    assert not ok.isEnabled()

    dialog._pole_kurs_pit.setText("4,3000")
    dialog._pole_tabela_pit.setText("173/A/NBP/2026")
    dialog._pole_kurs_vat.setText("4,3100")
    dialog._pole_tabela_vat.setText("173/B/NBP/2026")
    assert not ok.isEnabled()

    dialog._pole_data.setText("2026-12-23")
    assert ok.isEnabled()


def test_odmowa_odblokowuje_ekran_i_przycisk_dziala_po_poprawce(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Pierwszy zapis z kursem PIT 0 to odmowa `kurs.oryginal_korekty`: ekran przestaje być zajęty, przycisk wraca do
    stanu aktywnego i nic nie zostaje zapisane. Drugi zapis z poprawnym kursem przechodzi i zostaje w bazie."""
    ekran = _ekran_z_faktura(qtbot, watek_gotowy, tmp_path, waluta="EUR", rodzaj="KOR")
    _zaznacz(ekran, pomost_zadan, qtbot)
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

    _podstaw_dialog(monkeypatch, kurs_pit="0")
    with pomost_zadan.czekaj_na_blad(qtbot, ekran_modul._POL_KURS_ORYGINALU) as blok:
        ekran._przycisk_kurs_oryginalu.click()
    assert blok.args[1].kod == "kurs.oryginal_korekty"

    assert not ekran._zajety
    assert ekran._przycisk_kurs_oryginalu.isEnabled()

    _podstaw_dialog(monkeypatch, kurs_pit="4,3000")
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_KURS_ORYGINALU, *_POMOCNICZE, timeout=5000):
        ekran._przycisk_kurs_oryginalu.click()

    def _odczyt(c):
        return c.execute(
            "SELECT oryginal_kurs_pit, oryginal_tabela_pit, oryginal_kurs_vat, oryginal_tabela_vat, "
            "oryginal_data_kursu FROM faktura_zakupu WHERE id = 1"
        ).fetchone()

    wynik = _z_dysku(tmp_path / "test.db", _odczyt)
    assert tuple(wynik) == ("4.3000", "173/A/NBP/2026", "4.3100", "173/B/NBP/2026", "2026-12-23")
