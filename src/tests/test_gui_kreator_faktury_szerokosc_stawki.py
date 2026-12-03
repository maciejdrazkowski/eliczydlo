"""Kolumna stawki VAT w tabeli pozycji kreatora faktury mieści całą stawkę.

Mierzone z arkuszem stylu programu (`styl.arkusz()`, jak w uruchomionym
oknie), przy domyślnym rozmiarze kreatora: pole tekstu listy rozwijanej ma być
co najmniej tak szerokie jak napis każdej dopuszczonej stawki. Bez arkusza
metryki są inne niż w programie i pomiar nic by nie mówił."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QComboBox, QStyle, QStyleOptionComboBox

from eliczydlo.faktury.model import STAWKI_DOPUSZCZONE
from eliczydlo.gui import kreator_faktury as kreator_modul
from eliczydlo.gui import styl
from eliczydlo.gui.kreator_faktury import KreatorFakturyDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from tests.test_gui_faktury_sprzedaz import watek_gotowy  # noqa: F401 — fikstura


@pytest.fixture
def arkusz(qapp):
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _szerokosc_pola_tekstu(combo: QComboBox) -> int:
    opcje = QStyleOptionComboBox()
    combo.initStyleOption(opcje)
    pole = combo.style().subControlRect(
        QStyle.ComplexControl.CC_ComboBox, opcje, QStyle.SubControl.SC_ComboBoxEditField, combo
    )
    return pole.width()


def test_stawka_vat_miesci_sie_w_kolumnie_przy_domyslnym_rozmiarze(qtbot, arkusz, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, kreator_modul._POL_SZKIC):
        dialog = KreatorFakturyDialog(cfg, watek, stan, 2026)
        qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    assert dialog.size().toTuple() == (760, 640), "pomiar dotyczy domyślnego rozmiaru kreatora"
    dialog._przycisk_dodaj_pozycje.click()
    tabela = dialog._tabela_pozycji
    assert tabela.rowCount() == 2
    qtbot.wait(50)
    for wiersz in range(tabela.rowCount()):
        combo = tabela.cellWidget(wiersz, kreator_modul._INDEKS_STAWKA)
        assert isinstance(combo, QComboBox)
        assert combo.width() >= combo.sizeHint().width(), "komórka ścina listę poniżej jej szerokości"
        for stawka in STAWKI_DOPUSZCZONE:
            combo.setCurrentText(stawka)
            assert combo.currentText() == stawka
            napis = combo.fontMetrics().horizontalAdvance(stawka)
            assert _szerokosc_pola_tekstu(combo) >= napis, (
                f"stawka {stawka!r} ucięta: pole {_szerokosc_pola_tekstu(combo)} px, napis {napis} px"
            )
