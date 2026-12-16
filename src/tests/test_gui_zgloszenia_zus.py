"""Panel „Zgłoszenia ZUS (KEDU 5.7)” na ekranie Podatki.

Prawdziwy `WatekBazy` i prawdziwa usługa `zgloszenie_zus`: przycisk zapisuje plik ZUA właściciela z okresu
ubezpieczenia, okno pokazuje ścieżkę, SHA-256 i wydruk bez PESEL-u, a ZWUA bez daty końca tytułu to odmowa
z powodem pod przyciskiem. ZPA w JDG nie jest na liście. PESEL płatnika jest zmyślony (dane testowe ZUS).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QMessageBox

from eliczydlo.gui import polecenia
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.test_gui_podatki_dra_kedu import PESEL_TESTOWY, _ekran


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


@pytest.fixture
def bez_okien(monkeypatch):
    """`pokaz_blad_domenowy` otwiera modalne okno; w teście tylko je liczymy."""
    okna: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: okna.append(self.text()) or 0)
    return okna


def test_zua_wlasciciela_zapisuje_plik_i_pokazuje_sciezke_sha256_i_wydruk_bez_peselu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)
    assert panel._wybor_osoby.itemData(0) == "wlasciciel"
    assert panel._wybor_rodzaju.findData("ZPA") == -1, "ZPA tylko w spółce"
    assert panel._wybor_przyczyny.isHidden() and not panel._pasek_zpa.isVisibleTo(panel)

    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)

    plik = cfg.sciezka("eksport") / "ZUA-wlasciciel-2026-07-14.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel._sha256.text() == f"SHA-256: {sha}"
    tekst = panel._wydruk.toPlainText()
    assert tekst == polecenia.wydruk_kontrolny_zgloszenia_zus(panel.ostatni_plik)
    assert "ZUA (KEDU 5.7)" in tekst and "kod tytułu 05 10 00" in tekst and sha in tekst
    assert "termin zgłoszenia: 2026-07-21" in tekst
    assert PESEL_TESTOWY not in tekst and "Platnikowy" not in tekst
    assert panel._komunikat.text().startswith("Plik zapisany i zwalidowany")
    assert panel._przycisk.isEnabled()


def test_zwua_bez_daty_konca_tytulu_pokazuje_odmowe_bez_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)
    panel._wybor_rodzaju.setCurrentIndex(panel._wybor_rodzaju.findData("ZWUA"))
    assert not panel._wybor_przyczyny.isHidden()
    panel._wybor_przyczyny.setCurrentIndex(panel._wybor_przyczyny.findData("100"))

    panel._przycisk.click()
    qtbot.waitUntil(lambda: "nie powstało" in panel._komunikat.text(), timeout=10000)

    assert "nie ma daty końca" in panel._komunikat.text()
    assert panel.ostatni_plik is None and panel._wydruk.isHidden()
    assert panel._przycisk.isEnabled()
    assert len(bez_okien) == 1
    assert not any(cfg.sciezka("eksport").glob("ZWUA-*"))


def test_lista_osob_dodaje_umowy_z_kodem_tytulu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_zgloszenia_zus
    qtbot.waitUntil(lambda: panel._wybor_osoby.count() >= 1, timeout=10000)

    panel._wypelnij_osoby(
        [
            SimpleNamespace(id=7, imie="Anna", nazwisko="Testowa", kod_tytulu="011000"),
            SimpleNamespace(id=8, imie="Piotr", nazwisko="Bez", kod_tytulu=None),
        ]
    )

    # Właściciel i wspólnik są zawsze pierwsze (indeksy 0 i 1), umowy z kodem tytułu idą za nimi.
    assert panel._wybor_osoby.count() == 3
    assert panel._wybor_osoby.findData(7) == 2
    assert panel._wybor_osoby.findData(8) == -1, "nieodpłatne powołanie nie ma kodu tytułu"
    assert "umowa nr 7, kod 011000" in panel._wybor_osoby.itemText(2)
