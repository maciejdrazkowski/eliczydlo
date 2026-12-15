"""Panel „Plik XML PIT-36L za rok” na ekranie Podatki.

Prawdziwy `WatekBazy`, prawdziwy przycisk i prawdziwa usługa
`zeznanie_pit36l_xml`: to, co okno pokazuje (ścieżka, SHA-256, wydruk
kontrolny), ma być tym samym, co zapisał plik na dysku i co wypisuje CLI.
Odmowa pokazuje komunikat z nazwą brakującego klucza, a pod wynikiem i pod
odmową stoi zdanie, że plik do urzędu wysyła właściciel sam."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.bledy import PodatkiError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_pit36l_xml, pliki_zdalne, polecenia
from eliczydlo.gui.screens import podatki as podatki_modul
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.test_pit36l_xml import _GOLDEN_2026, _zbuduj_rok_2026
from tests.test_polecenia_pit36l_xml import _zbuduj_rok_strata_2026

_ADRES = "ul. Testowa 1, 00-001 Testowo"


def _cfg(tmp_path: Path, *, adres: bool = True) -> Konfiguracja:
    podatnik: dict[str, object] = {
        "imie": "Jan",
        "nazwisko": "Testowy",
        "data_urodzenia": date(1990, 1, 1),
    }
    if adres:
        podatnik["adres_zamieszkania"] = _ADRES
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": podatnik,
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {"kod_urzedu_skarbowego": "0202"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _ekran(qtbot, tmp_path: Path, pomost_zadan, *, adres: bool = True, zbuduj=_zbuduj_rok_2026):
    cfg = _cfg(tmp_path, adres=adres)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    zbuduj(conn)
    conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def test_przycisk_zapisuje_plik_i_pokazuje_sciezke_sha256_i_wydruk(
    qtbot, tmp_path, pomost_zadan, zamknij_watek
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    assert panel._przycisk.text() == "Plik XML PIT-36L za rok"
    assert panel._wydruk.isHidden() and panel._sciezka.isHidden()

    panel._selektor_rok.setValue(2026)
    with qtbot.waitSignal(panel.plik_gotowy, timeout=10000):
        panel._przycisk.click()

    plik = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    bajty = plik.read_bytes()
    assert bajty == _GOLDEN_2026.read_bytes()
    assert panel._sciezka.text() == f"Plik: {pliki_zdalne.opis_pliku(plik, tryb_zdalny=watek.tryb_zdalny)}"
    assert panel._sha256.text() == f"SHA-256: {hashlib.sha256(bajty).hexdigest()}"
    tekst = panel._wydruk.toPlainText()
    assert tekst == polecenia.wydruk_kontrolny_xml_pit36l(panel.ostatni_plik)
    assert "| P_28 |" in tekst and _ADRES in tekst
    assert f"SHA-256: {hashlib.sha256(bajty).hexdigest()}" in tekst
    assert not panel._wydruk.isHidden() and not panel._sciezka.isHidden()
    assert panel._zdanie_wysylka.text() == polecenia.ZDANIE_WYSYLKA_XML_PIT36L
    assert "wysyła właściciel sam" in panel._zdanie_wysylka.text()
    assert panel._przycisk.isEnabled()


def test_plik_serwera_otwiera_sie_z_katalogu_podrecznego_tylko_w_oknie_zdalnym(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    otwarte: list[str] = []
    monkeypatch.setattr(
        pliki_zdalne.QDesktopServices, "openUrl", staticmethod(lambda url: otwarte.append(url.toLocalFile()) or True)
    )
    assert panel._otworz_plik.isHidden()

    panel._selektor_rok.setValue(2026)
    with qtbot.waitSignal(panel.plik_gotowy, timeout=10000):
        panel._przycisk.click()

    plik = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    if not watek.tryb_zdalny:
        # Plik leży na tym komputerze: przycisk pobierania się nie pojawia.
        assert panel._otworz_plik.isHidden()
        return
    assert not panel._otworz_plik.isHidden()
    panel._otworz_plik.click()
    qtbot.waitUntil(lambda: len(otwarte) == 1, timeout=10000)
    assert otwarte[0] != str(plik)
    assert Path(otwarte[0]).read_bytes() == plik.read_bytes()
    assert Path(otwarte[0]).is_relative_to(watek.katalog_podreczny_pliku("x").parent.parent)
    assert watek.lacze.pobrania_plikow == [str(plik)]
    # Plik pod tą samą ścieżką bywa zapisany od nowa, więc przycisk pobiera go świeżo.
    panel._otworz_plik.click()
    qtbot.waitUntil(lambda: len(otwarte) == 2, timeout=10000)
    assert watek.lacze.pobrania_plikow == [str(plik)] * 2
    # Nowy zapis chowa przycisk do czasu wyniku: stary plik nie jest już „tym” plikiem.
    panel._przycisk.setEnabled(False)
    panel._zapisz_plik()
    assert panel._otworz_plik.isHidden()


def test_odmowa_pokazuje_nazwe_brakujacego_klucza_i_zdanie_o_wysylce(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan, adres=False)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    okna: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: okna.append(self.text()) or QMessageBox.StandardButton.Ok
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk.click()
    qtbot.wait(50)

    assert len(okna) == 1 and "adres_zamieszkania" in okna[0]
    assert "adres_zamieszkania" in panel._komunikat.text()
    assert panel._komunikat.text().startswith("Plik XML nie powstał.")
    assert panel._zdanie_wysylka.text() == polecenia.ZDANIE_WYSYLKA_XML_PIT36L
    assert panel._wydruk.isHidden() and panel.ostatni_plik is None
    assert panel._przycisk.isEnabled()
    assert not (cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml").exists()


def test_notatka_uslugi_o_nieaktualnym_pliku_jest_w_oknie_i_pod_przyciskiem(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Usługa dopisuje do wyjątku notatkę (`add_note`) o poprzednim pliku
    zmienionym na `.nieaktualny`; okno komunikatu i panel mają ją pokazać."""
    _cfg_, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l

    def odmowa(*_args, **_kwargs):
        blad = PodatkiError("Rok 2026 kończy się stratą.")
        blad.add_note("Poprzedni plik zmieniono na 2026-pit36l.xml.nieaktualny — nie składaj go.")
        raise blad

    monkeypatch.setattr(polecenia, "zapisz_xml_pit36l", odmowa)
    okna: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: okna.append(self.text()) or QMessageBox.StandardButton.Ok
    )

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk.click()
    qtbot.wait(50)

    assert len(okna) == 1
    assert "kończy się stratą" in okna[0] and ".nieaktualny — nie składaj go." in okna[0]
    assert ".nieaktualny — nie składaj go." in panel._komunikat.text()


def test_rok_bez_wzoru_to_odmowa_z_powodem(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    _cfg_, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    okna: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: okna.append(self.text()) or QMessageBox.StandardButton.Ok
    )
    panel._selektor_rok.setValue(2031)

    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk.click()
    qtbot.wait(50)

    assert len(okna) == 1 and "2031" in okna[0] and "wzoru" in okna[0]
    assert "2031" in panel._komunikat.text()


def test_wyczysc_przywraca_stan_poczatkowy(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    _cfg_, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    with qtbot.waitSignal(panel.plik_gotowy, timeout=10000):
        panel._przycisk.click()

    panel.wyczysc()

    assert panel._wydruk.toPlainText() == "" and panel._sciezka.text() == ""
    assert panel._wydruk.isHidden() and panel.ostatni_plik is None
    assert panel._komunikat.text() == dialogi_pit36l_xml._ZDANIE_PUSTE
    assert panel._przycisk.isEnabled()


def test_przycisk_wysylki_testowej_jest_nieaktywny_do_pliku_i_dostaje_go_w_dialogu(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """F-C: przycisk obok „Plik XML PIT-36L za rok” (dodany przez
    `dodaj_akcje`) czeka na `plik_gotowy`, gaśnie po unieważnieniu pliku,
    a jego klik wpisuje w dialog wysyłki ścieżkę świeżo zapisanego pliku."""
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    przycisk = ekran._przycisk_wyslij_xml
    argumenty: list[dict] = []

    class Dialog:
        def __init__(self, **kw) -> None:
            argumenty.append(kw)

        def exec(self) -> QDialog.DialogCode:
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(podatki_modul, "WysylkaTestowaEDeklaracjiDialog", Dialog)
    assert przycisk.parent() is panel and not przycisk.isEnabled()

    with qtbot.waitSignal(panel.plik_gotowy, timeout=10000):
        panel._przycisk.click()
    plik = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36l.xml"
    assert przycisk.isEnabled()

    przycisk.click()
    assert len(argumenty) == 1
    assert argumenty[0]["plik_startowy"] == plik and argumenty[0]["rok_zeznania"] == 2026
    assert argumenty[0]["katalog_startowy"] == plik.parent

    panel.wyczysc()
    assert not przycisk.isEnabled()


def test_odmowa_przy_ponownym_zapisie_gasi_przycisk_wysylki(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Po udanym pliku odmowa kolejnego zapisu (usługa oznacza stary plik jako
    `.nieaktualny`) nie zostawia aktywnego przycisku wysyłki."""
    _cfg_, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l
    with qtbot.waitSignal(panel.plik_gotowy, timeout=10000):
        panel._przycisk.click()
    assert ekran._przycisk_wyslij_xml.isEnabled()

    monkeypatch.setattr(
        polecenia, "zapisz_xml_pit36l", lambda *_a, **_k: (_ for _ in ()).throw(PodatkiError("Rok bez wzoru."))
    )
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Ok)
    with qtbot.waitSignal(pomost_zadan.blad, timeout=10000):
        panel._przycisk.click()
    qtbot.wait(50)

    assert not ekran._przycisk_wyslij_xml.isEnabled() and panel.ostatni_plik is None


def test_strata_roku_daje_plik_ze_strata_w_poz_31_w_oknie(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Rok ze stratą nie jest odmową: okno pokazuje plik, poz. 30 zero i poz. 31 z kwotą straty."""
    _cfg_, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan, zbuduj=_zbuduj_rok_strata_2026)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36l

    with qtbot.waitSignal(panel.plik_gotowy, timeout=10000):
        panel._przycisk.click()

    tekst = panel._wydruk.toPlainText()
    assert "| P_30 |" in tekst and "| P_31 |" in tekst
    assert panel.ostatni_plik.pozycje.kwota("P_31") == Decimal("5000")
