"""Panel „Plik DRA (KEDU) za miesiąc” na ekranie Podatki.

Prawdziwy `WatekBazy`, prawdziwe przyciski i prawdziwa usługa `dra_kedu`:
okno pokazuje ścieżkę, SHA-256 i wydruk kontrolny pliku z dysku (bez
PESEL-u), odmowę z powodem, a odnotowanie złożenia zapisuje wpis ze skrótem
pliku. PESEL płatnika jest zmyślony (dane testowe ZUS)."""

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
from eliczydlo.gui import polecenia
from eliczydlo.gui.pliki_zdalne import opis_pliku
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import ubezpieczenie as podatki_ubezpieczenie
from tests.conftest import oznacz_profil_vat
from tests.test_gui_podatki_pit36l_xml import _cfg

PESEL_TESTOWY = "44051401458"
OKRES = "2026-09"


def _ekran(qtbot, tmp_path: Path, pomost_zadan, *, kod_tytulu: str = "05 10 00", zakres: tuple[str, ...] = ("zdrowotne",)):
    cfg = _cfg(tmp_path)
    # Data urodzenia zgodna z PESEL-em testowym (generator sprawdza je razem).
    cfg.dane_surowe["podatnik"]["data_urodzenia"] = date(1944, 5, 14)
    # II.p6 DRA właściciela z configu; bez niej program odmawia (poradnik ZUS DRA).
    cfg.dane_surowe.setdefault("zus", {})["nazwa_skrocona_platnika"] = "Testowa JDG"
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_profil_vat(conn)
    uid = podatki_ubezpieczenie.zapisz_ubezpieczonego(
        conn, imie="Jan", nazwisko="Platnikowy", pesel=PESEL_TESTOWY, rola="wlasciciel"
    )
    podatki_ubezpieczenie.zapisz_okres(
        conn,
        ubezpieczony_id=uid,
        kod_tytulu=kod_tytulu,
        obowiazuje_od=date(2026, 7, 14),
        obowiazuje_do=None,
        podstawa_zdrowotnej="dochod",
        podstawa_deklarowana=None,
        zakres_skladek=zakres,
    )
    podatki_ubezpieczenie.zapisz_podstawe_etatu(
        conn, ubezpieczony_id=uid, miesiac_od="2026-07", miesiac_do=None, kwota=Decimal("5000.00")
    )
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


def _zapisz_przez_podglad(qtbot, panel) -> None:
    """Zapis po podglądzie: „Pokaż DRA”, a dopiero potem „Zapisz plik” z jego skrótem."""
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk_zapisu.isEnabled(), timeout=10000)
    panel._przycisk_zapisu.click()


def test_przycisk_zapisuje_plik_i_pokazuje_sciezke_sha256_i_wydruk_bez_peselu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    assert panel._wydruk.isHidden() and not panel._przycisk_odnotuj.isEnabled()

    panel._pole_okres.setText(OKRES)
    _zapisz_przez_podglad(qtbot, panel)
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)

    plik = cfg.sciezka("biezace") / "2026" / "zus" / f"{OKRES}-dra-01-kedu.xml"
    sha = hashlib.sha256(plik.read_bytes()).hexdigest()
    assert panel._sciezka.text() == f"Plik: {opis_pliku(plik, tryb_zdalny=watek.tryb_zdalny)}"
    assert panel._sha256.text() == f"SHA-256: {sha}"
    tekst = panel._wydruk.toPlainText()
    assert tekst == polecenia.wydruk_kontrolny_dra_kedu(panel.ostatni_plik)
    assert "05 10" in tekst and sha in tekst
    assert PESEL_TESTOWY not in tekst and "Platnikowy" not in tekst
    assert panel._zdanie_importu.text() == polecenia.ZDANIE_IMPORT_DRA_KEDU
    assert panel._przycisk.isEnabled() and panel._przycisk_odnotuj.isEnabled()


def test_zmiana_pola_po_podgladzie_wylacza_zapis(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Po „Pokaż DRA” zmiana miesiąca, korekty albo VIII.02 wyłącza „Zapisz plik”: zapis idzie tylko z tym, co pokazano."""
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    panel._pole_okres.setText(OKRES)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk_zapisu.isEnabled(), timeout=10000)

    panel._pole_okres.setText("2026-08")
    assert not panel._przycisk_zapisu.isEnabled()

    panel._pole_okres.setText(OKRES)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk_zapisu.isEnabled(), timeout=10000)
    panel._korekta.setChecked(True)
    assert not panel._przycisk_zapisu.isEnabled()

    panel._korekta.setChecked(False)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk_zapisu.isEnabled(), timeout=10000)
    panel._pole_stanowisk.setText("2")
    assert not panel._przycisk_zapisu.isEnabled()


def test_odnotowanie_zapisuje_wpis_z_sha256_pliku(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    panel._pole_okres.setText(OKRES)
    _zapisz_przez_podglad(qtbot, panel)
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)
    sha = panel.ostatni_plik.sha256

    panel._pole_zlozono.setText("2026-10-15")
    panel._przycisk_odnotuj.click()
    qtbot.waitUntil(lambda: "Odnotowano" in panel._wynik_odnotowania.text(), timeout=10000)

    conn = db.polacz(sciezka_bazy)
    wiersze = conn.execute("SELECT kanal, rodzaj, okres, sha256_pliku FROM zlozenie").fetchall()
    conn.close()
    assert [tuple(w) for w in wiersze] == [("zus_dra", "ZUS DRA", OKRES, sha)]


def test_odnotowanie_pliku_zmienionego_po_wydruku_to_odmowa(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    _cfg_, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    panel._pole_okres.setText(OKRES)
    _zapisz_przez_podglad(qtbot, panel)
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)
    panel.ostatni_plik.sciezka.write_bytes(b"inny plik")

    panel._pole_zlozono.setText("2026-10-15")
    panel._przycisk_odnotuj.click()
    qtbot.waitUntil(lambda: "Wpis nie powstał" in panel._wynik_odnotowania.text(), timeout=10000)

    assert "inny SHA-256" in panel._wynik_odnotowania.text()
    conn = db.polacz(sciezka_bazy)
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 0
    conn.close()


def test_odmowa_innego_kodu_tytulu_pokazuje_powod_bez_wyniku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    cfg, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan, kod_tytulu="05 70 00")
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    panel._pole_okres.setText(OKRES)

    panel._przycisk.click()
    qtbot.waitUntil(lambda: "Plik DRA nie powstał" in panel._komunikat.text(), timeout=10000)

    komunikat = panel._komunikat.text()
    assert "05 70 00" in komunikat
    assert "preferencyjne_skladki" in komunikat
    assert "nie ma zapisanej ulgi" in komunikat
    assert "ulga-skladkowa" in komunikat
    assert PESEL_TESTOWY not in panel._komunikat.text()
    assert panel.ostatni_plik is None and panel._wydruk.isHidden()
    assert not panel._przycisk_odnotuj.isEnabled() and panel._przycisk.isEnabled()
    assert len(bez_okien) == 1
    assert not (cfg.sciezka("biezace") / "2026" / "zus" / f"{OKRES}-dra-01-kedu.xml").exists()


def test_wyczysc_przywraca_stan_poczatkowy(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran, _ = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    panel._pole_okres.setText(OKRES)
    _zapisz_przez_podglad(qtbot, panel)
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)

    panel.wyczysc()

    assert panel.ostatni_plik is None and panel._wydruk.isHidden()
    assert not panel._przycisk_odnotuj.isEnabled() and panel._sha256.text() == ""


def test_korekta_zaznaczona_bez_zmian_danych_odmawia_i_nie_zapisuje_numeru_02(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, bez_okien
):
    """Pole „korekta” idzie z okna do usługi: po złożeniu nr 01 i niezmienionych danych korekta to odmowa,
    a plik nr 02 nie powstaje."""
    cfg, watek, ekran, sciezka_bazy = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_dra_kedu
    panel._pole_okres.setText(OKRES)
    _zapisz_przez_podglad(qtbot, panel)
    qtbot.waitUntil(lambda: panel.ostatni_plik is not None, timeout=10000)
    panel._pole_zlozono.setText("2026-10-15")
    panel._przycisk_odnotuj.click()
    qtbot.waitUntil(lambda: "Odnotowano" in panel._wynik_odnotowania.text(), timeout=10000)

    panel._korekta.setChecked(True)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: "Plik DRA nie powstał" in panel._komunikat.text(), timeout=10000)

    assert "nie zmieniły się" in panel._komunikat.text() and "nr 01" in panel._komunikat.text()
    assert panel.ostatni_plik is None and panel._wydruk.isHidden()
    assert len(bez_okien) == 1
    assert not (cfg.sciezka("biezace") / "2026" / "zus" / f"{OKRES}-dra-02-kedu.xml").exists()
    conn = db.polacz(sciezka_bazy)
    assert conn.execute("SELECT COUNT(*) FROM zlozenie").fetchone()[0] == 1
    conn.close()
