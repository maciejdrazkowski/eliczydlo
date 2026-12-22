"""Dialogi z długimi napisami mieszczą się w oknie 1180 x 820 px.

Zwykłe `QCheckBox` trzyma cały napis w jednej linii, więc zdanie objaśnienia rozpychało dialog do 1597 i 1414 px, a przycisk
zapisu wychodził poza ekran laptopa 1366 px. Test pokazuje dialog z arkuszem stylów aplikacji (bez niego szerokości są
inne) i sprawdza, że dialog nie przekracza 1100 x 780 px i że przycisk zapisu leży w całości w dialogu. Dialogi z
przewijaniem sprawdzane są też przy oknie niższym niż treść: treść przewija się w pionie, a przycisk zostaje na dole.
Kliknięcie w zawijany napis zmienia stan pola. Dialogi budowane są bez bazy i bez wątku, więc test nie zostawia wątku."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from decimal import Decimal

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QScrollArea

from eliczydlo.bank.dopasowanie import WierszDoPrzejrzenia
from eliczydlo.gui import styl
from eliczydlo.gui.dialogi_ksef import ZaksiegujZakupDialog
from eliczydlo.gui.dialogi_srodki_trwale import PrzyjmijSrodekDialog
from eliczydlo.gui.screens.bank import _DialogRozstrzygniecia
from eliczydlo.gui.screens.zamkniecia import _RemanentKoncowyDialog, _RemanentPoczatkowyDialog
from eliczydlo.gui.uklady import PoleWyboruZawijane
from eliczydlo.gui.zakonczenie_dzialalnosci import _DialogDaty
from eliczydlo.ksef.widok import WierszFakturyZakupu

MAKS_SZEROKOSC = 1100
MAKS_WYSOKOSC = 780


def _zaksieguj_zakup() -> QDialog:
    wiersz = WierszFakturyZakupu(
        id=1,
        nr_ksef="KSEF-1",
        numer_faktury="FV/1",
        sprzedawca_nip="1112223344",
        # Długa nazwa sprzedawcy: nagłówek dialogu ma się zawinąć, a nie rozpychać okno.
        sprzedawca_nazwa="Dostawca z bardzo długą nazwą spółki z ograniczoną odpowiedzialnością " * 3,
        data_wystawienia="2026-08-01",
        data_trwalego_zapisu="2026-08-01",
        netto=Decimal("100.00"),
        vat=Decimal("23.00"),
        brutto=Decimal("123.00"),
        status_walidacji_xsd="ok",
        status_ksiegowania="niezaksiegowana",
        status_opis="niezaksięgowana",
        sciezka_xml="x.xml",
        mozna_zaksiegowac=True,
    )
    return ZaksiegujZakupDialog(wiersz)


def _przyjmij_srodek() -> QDialog:
    # Opis faktury z bazy jest długi: lista ma go nie rozpychać, a pozycje zostają w liście.
    opis = "FV/2026/08/0001 — Dostawca z bardzo długą nazwą spółki z ograniczoną odpowiedzialnością — 123,00 zł"
    return PrzyjmijSrodekDialog(faktury_zakupu=[(1, opis), (2, opis + " (kopia)")])


def _remanent_poczatkowy() -> QDialog:
    return _RemanentPoczatkowyDialog(2026)


def _remanent_koncowy() -> QDialog:
    return _RemanentKoncowyDialog(2026)


def _rozstrzygniecie_bez_kandydata() -> QDialog:
    # Pozycja bez propozycji: dwa pola wyboru i etykiety z długimi napisami, bez bazy i bez wątku.
    wiersz = WierszDoPrzejrzenia(
        pozycja_id=7,
        kwota=Decimal("-500.00"),
        opis="przelew za fakturę zakupu od dostawcy z długim tytułem przelewu z wyciągu bankowego",
        kandydat=None,
    )
    return _DialogRozstrzygniecia(wiersz)


def _zakonczenie_daty() -> QDialog:
    return _DialogDaty()


# (budowniczy, czy dialog przewija treść w QScrollArea). Remanenty i rozstrzygnięcie mają treść bez przewijania.
_DIALOGI = [
    pytest.param(_zaksieguj_zakup, True, id="zaksieguj_zakup"),
    pytest.param(_przyjmij_srodek, True, id="przyjmij_srodek"),
    pytest.param(_remanent_poczatkowy, False, id="remanent_poczatkowy"),
    pytest.param(_remanent_koncowy, False, id="remanent_koncowy"),
    pytest.param(_rozstrzygniecie_bez_kandydata, False, id="rozstrzygniecie_bez_kandydata"),
    pytest.param(_zakonczenie_daty, False, id="zakonczenie_daty"),
]

# Dialogi, w których jest zawijane pole wyboru: klik w napis musi je przełączać.
_DIALOGI_Z_POLAMI = [
    pytest.param(_zaksieguj_zakup, id="zaksieguj_zakup"),
    pytest.param(_przyjmij_srodek, id="przyjmij_srodek"),
    pytest.param(_remanent_poczatkowy, id="remanent_poczatkowy"),
    pytest.param(_remanent_koncowy, id="remanent_koncowy"),
    pytest.param(_rozstrzygniecie_bez_kandydata, id="rozstrzygniecie_bez_kandydata"),
]


def _w_dialogu(dialog: QDialog, widget) -> bool:
    """Czy cały `widget` mieści się w prostokącie dialogu (współrzędne dialogu)."""
    polozenie = widget.mapTo(dialog, QPoint(0, 0))
    return dialog.rect().contains(QRect(polozenie, widget.size()))


@pytest.mark.parametrize(("zbuduj", "przewija"), _DIALOGI)
def test_dialog_miesci_sie_w_oknie_z_przyciskiem_zapisu(zbuduj, przewija, qtbot):
    qapp = QApplication.instance()
    qapp.setStyleSheet(styl.arkusz())
    try:
        dialog = zbuduj()
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)

        assert dialog.width() <= MAKS_SZEROKOSC, f"dialog {dialog.width()} px szeroki"
        assert dialog.height() <= MAKS_WYSOKOSC, f"dialog {dialog.height()} px wysoki"
        przycisk = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        assert _w_dialogu(dialog, przycisk), "przycisk zapisu wychodzi poza dialog"

        if przewija:
            # Okno niższe niż treść: pola przewijają się w pionie, a przycisk zapisu zostaje na dole.
            dialog.resize(dialog.width(), 300)
            qtbot.wait(20)
            przewijanie = dialog.findChild(QScrollArea)
            assert przewijanie.verticalScrollBar().maximum() > 0
            assert _w_dialogu(dialog, przycisk), "przy niskim oknie przycisk zapisu wychodzi poza dialog"
    finally:
        qapp.setStyleSheet("")


@pytest.mark.parametrize("zbuduj", _DIALOGI_Z_POLAMI)
def test_klikniecie_w_zawijany_napis_zmienia_pole(zbuduj, qtbot):
    qapp = QApplication.instance()
    qapp.setStyleSheet(styl.arkusz())
    try:
        dialog = zbuduj()
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)

        pola = [pole for pole in dialog.findChildren(PoleWyboruZawijane) if pole.isVisible() and pole.isEnabled()]
        assert pola, "dialog nie ma widocznych zawijanych pól wyboru: test nie ma czego sprawdzić"
        for pole in pola:
            stan = pole.isChecked()
            # Środek pola to napis, a `hitButton` obejmuje całe pole: klik trafia w napis tak samo jak w zwykłym polu.
            qtbot.mouseClick(pole, Qt.MouseButton.LeftButton, pos=QPoint(pole.width() // 2, pole.height() // 2))
            assert pole.isChecked() is not stan, f"kliknięcie w napis nie zmieniło pola: {pole.text()[:60]!r}"
    finally:
        qapp.setStyleSheet("")
