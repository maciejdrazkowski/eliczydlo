"""Panel „DRA i RCA płatnika” na ekranie Podatki (okno), obok panelu DRA właściciela.

Prawdziwy `WatekBazy` i prawdziwe usługi. JDG z właścicielem na pełnym ZUS i pracownicą
z zatwierdzoną listą za listopad: sumy policzone ręcznie w `test_zus_kedu_platnika.py`
(IV.37 3686,69, VI.07 898,51, VII.03 291,47, IX.02 4876,67). Wpłata w terminie daje kol. 15
1228,80 (`test_place_wplaty.py`). PESEL właściciela jest zmyślony (dane testowe ZUS) i nie
może trafić do okna. Nkup i kod QR w JDG to odmowa usługi, nic nie zapisują."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.podatki import wplaty as podatki_wplaty
from tests.conftest import kontekst_testowy, oznacz_podmiot
from tests.test_gui_podatki_pit36l_xml import _cfg
from tests.test_zus_kedu_platnika import _anna_zatwierdzona, _wlasciciel_jdg

PESEL_WLASCICIEL = "75031500005"
OKRES = "2026-12"
PLIK = f"{OKRES}-dra-platnika-kedu.xml"


def _ekran(qtbot, tmp_path: Path, pomost_zadan, *, z_osobami: bool = True):
    cfg = _cfg(tmp_path)
    # Dane osoby fizycznej z `[podatnik]` (DRA bierze je z configu), data zgodna z PESEL-em.
    cfg.dane_surowe["podatnik"].update(imie="Jan", nazwisko="Testowy", data_urodzenia=date(1975, 3, 15))
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    kontekst = kontekst_testowy("DRA płatnika: dane testowe")
    kpir_model.zapisz_remanent_poczatkowy(conn, rok=2026, data_spisu=date(2026, 1, 1), wartosc=Decimal("0"))
    _wlasciciel_jdg(conn)
    if z_osobami:
        _anna_zatwierdzona(cfg, conn, kontekst)
    conn.commit()
    conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    return cfg, watek, ekran, sciezka_bazy


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


@pytest.fixture
def bez_okien(monkeypatch):
    """`pokaz_blad_domenowy` otwiera modalne okno — w teście tylko je liczymy."""
    okna: list[str] = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: okna.append(self.text()) or 0)
    return okna


def _wymog_i_plik(qtbot, panel) -> None:
    panel._pole_okres.setText(OKRES)
    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: panel._przycisk.isEnabled(), timeout=10000)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)


def test_wymog_i_plik_z_osobami_pokazuja_sumy_i_sha256_bez_peselu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    assert panel._wydruk.isHidden() and not panel._przycisk_odnotuj.isEnabled()

    _wymog_i_plik(qtbot, panel)

    assert "jest wymagana" in panel._wymog.text()
    plik = cfg.sciezka("biezace") / "2026" / "zus" / PLIK
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel._sha256.text() == f"SHA-256: {sha}"
    wydruk = panel._wydruk.toPlainText()
    assert "Składki społeczne (IV.37): 3686.69 zł" in wydruk
    assert "Składka zdrowotna (VI.07): 898.51 zł" in wydruk
    assert "FP, FS i FGŚP (VII.03): 291.47 zł" in wydruk
    assert "Do zapłaty (IX.02): 4876.67 zł" in wydruk
    assert PESEL_WLASCICIEL not in wydruk and PESEL_WLASCICIEL not in panel._komunikat.text()
    assert panel._przycisk_odnotuj.isEnabled()


def test_odnotowanie_zapisuje_wpis_zus_dra_z_sha256_pliku(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    _wymog_i_plik(qtbot, panel)
    sha = panel.ostatni_plik.sha256

    panel._pole_zlozono.setText("2027-01-15")
    panel._przycisk_odnotuj.click()
    qtbot.waitUntil(lambda: "Odnotowano" in panel._wynik_odnotowania.text(), timeout=10000)

    conn = db.polacz(sciezka_bazy)
    wiersze = conn.execute("SELECT kanal, rodzaj, okres, sha256_pliku FROM zlozenie").fetchall()
    conn.close()
    assert [tuple(w) for w in wiersze] == [("zus_dra", "ZUS DRA", OKRES, sha)]


def test_bez_osob_wymog_mowi_nie_jest_wymagana_i_nie_daje_przycisku_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan, z_osobami=False)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)

    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: "nie jest wymagana" in panel._wymog.text(), timeout=10000)

    assert "brak osób zgłoszonych" in panel._wymog.text()
    assert not panel._przycisk.isEnabled()
    assert panel.ostatni_plik is None


def test_wplata_w_terminie_zapisuje_wplate_i_kol15_w_miesiacu_naleznosci(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)
    panel._pole_data_wplaty.setText("2027-01-20")
    panel._pole_kwota_wplaty.setText("4876,67")

    panel._przycisk_wplaty.click()
    qtbot.waitUntil(lambda: panel._wynik_wplaty.text() != "", timeout=10000)

    assert "nie zapisana" not in panel._wynik_wplaty.text()
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute(
            "SELECT COUNT(*) FROM wplata WHERE rodzaj = ?", (podatki_wplaty.RODZAJ_SKLADKI_ZUS_PLATNIKA,)
        ).fetchone()[0]
        kol15 = conn.execute(
            "SELECT kol15_pozostale_wydatki FROM kpir_wpis WHERE miesiac = '2026-11'"
        ).fetchall()
    finally:
        conn.close()
    assert liczba == 1
    assert [Decimal(k[0]) for k in kol15] == [Decimal("1228.80")]


def test_nkup_w_jdg_pokazuje_odmowe_i_nic_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    panel._pole_okres.setText(OKRES)

    panel._przycisk_nkup.click()
    qtbot.waitUntil(lambda: "Nkup nie ujęty" in panel._wynik_nkupu.text(), timeout=10000)

    assert "dotyczy spółki" in panel._wynik_nkupu.text()
    assert len(bez_okien) == 1
    conn = db.polacz(sciezka_bazy)
    liczba = conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0]
    conn.close()
    assert liczba == 0


def test_zasilek_zus_w_oknie_zapisuje_wiersz_jak_w_usludze(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Okno woła `dodaj_nieobecnosc_zus_rsa`, tę samą usługę co strona i CLI: jeden wiersz dla Anny
    # (pracownica z zatwierdzonej listy), 2–4.11.2026, kod 313. Parytet z CLI i stroną jest w
    # `test_web_dra_rca_platnika.py`.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-02")
    panel._zasilek_do.setText("2026-11-04")

    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != "", timeout=10000)

    assert panel._wynik_zasilku.text() == "Dopisano zasiłek ZUS nr 1."
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT kod_swiadczenia, miesiac_naleznosci, okres_od, okres_do FROM nieobecnosc_zus_rsa"
        ).fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("313", "2026-11", "2026-11-02", "2026-11-04")]


def test_usuniecie_zasilku_w_oknie_z_listy_nieobecnosci_dra(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    # Zasiłek dopisany w oknie wchodzi do listy nieobecności DRA za grudzień (miesiąc wypłaty). Usunięcie
    # zaznaczonego wiersza idzie tą samą usługą co `place zasilek-zus usun`: wiersz w ZUSRSA znika.
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_rca
    qtbot.waitUntil(lambda: panel._zasilek_umowa.count() > 1, timeout=10000)
    panel._zasilek_umowa.setCurrentIndex(1)
    panel._zasilek_miesiac.setText("2026-11")
    panel._zasilek_od.setText("2026-11-02")
    panel._zasilek_do.setText("2026-11-04")
    panel._przycisk_zasilku.click()
    qtbot.waitUntil(lambda: panel._wynik_zasilku.text() != "", timeout=10000)

    panel._pole_okres.setText("2026-12")
    panel._przycisk_wymogu.click()
    qtbot.waitUntil(lambda: panel._tabela_nieobecnosci.rowCount() == 1, timeout=10000)
    panel._tabela_nieobecnosci.selectRow(0)
    assert panel._przycisk_usun_nieobecnosc.isEnabled()

    panel._przycisk_usun_nieobecnosc.click()
    qtbot.waitUntil(lambda: panel._wynik_nieobecnosci.text() != "", timeout=10000)

    assert panel._wynik_nieobecnosci.text().startswith("Usunięto nieobecność: ")
    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute("SELECT COUNT(*) FROM nieobecnosc_zus_rsa").fetchone()[0]
    finally:
        conn.close()
    assert liczba == 0
