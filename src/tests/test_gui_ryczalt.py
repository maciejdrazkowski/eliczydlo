"""Ekran „Podatki > Ryczałt" okna: odczyt ewidencji roku przez wątek bazy
pokazuje wpisy z bazy. Dialogi dopisania i JPK nie są tu klikane; ich wołanie
to te same adaptery co strona (`tests/web/test_web_ryczalt.py`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.xsd import WalidatorXSD
from eliczydlo.gui.screens.ryczalt import _POL_PIT28_XML, EkranRyczalt, _PitDialog
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import pit28_xml
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import XSD_DIR, kontekst_testowy, oznacz_podmiot, zasiej_zus_wlasciciela
from tests.test_uslugi_ryczalt import _dodaj, _zbuduj_baze
from tests.test_uslugi_ryczalt_pit28_xml import _ADRES


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "cron"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "dane/test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    from eliczydlo.gui.watek_bazy import WatekBazy

    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def test_ekran_pokazuje_wpis_roku_z_bazy(qtbot, watek_gotowy):
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date.today(),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/2026/1",
        data_wpisu=date.today(),
        dzisiaj=date.today(),
    )
    conn.close()

    stan = StanAplikacji(rok_domyslny=date.today().year, srodowisko_domyslne="test")
    ekran = EkranRyczalt(cfg, watek, stan)
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran._tabela.item(0, 3).text() == "1"
    assert ekran._tabela.item(0, 4).text() == ""
    assert ekran._tabela.item(0, 5).text() == "17 %"
    assert ekran._tabela.item(0, 7).text() == "FV/2026/1"
    assert "Wpisów: 1" in ekran._suma.text()


def test_ekran_podaza_za_rokiem_z_naglowka(qtbot, watek_gotowy):
    """Zmiana roku w nagłówku (`stan.rok_podatkowy`) i `odswiez` pokazują ewidencję tego roku.
    Wpis z 2026 nie jest widoczny przy roku 2027 i wraca po przełączeniu na 2026.
    Najpierw czeka na wynik roku 2027 (pusty), żeby późna odpowiedź nie nadpisała roku 2026."""
    cfg, watek, sciezka_bazy = watek_gotowy
    conn = db.polacz(sciezka_bazy)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(2025, 1, 1),
        forma_opodatkowania="ryczalt",
        status_vat="czynny",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="0202",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1",
    )
    uslugi_ryczalt.dodaj_przychod(
        conn,
        kontekst=kontekst_testowy(),
        data_uzyskania=date(2026, 3, 2),
        kwota=Decimal("1000"),
        punkt="1",
        numer_dowodu="FV/2026/1",
        data_wpisu=date(2026, 3, 2),
        dzisiaj=date(2026, 3, 2),
    )
    conn.close()

    stan = StanAplikacji(rok_domyslny=2027, srodowisko_domyslne="test")
    ekran = EkranRyczalt(cfg, watek, stan)
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._suma.text().startswith("Wpisów: 0"), timeout=5000)
    assert ekran.tytul_karty.text() == "Ewidencja 2027"
    assert ekran._tabela.rowCount() == 0

    stan.rok_podatkowy = 2026
    ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran.tytul_karty.text() == "Ewidencja 2026"
    assert ekran._tabela.item(0, 7).text() == "FV/2026/1"
    assert "Suma przychodów 2026: 1000,00." in ekran._suma.text()


def test_dialog_jpk_bierze_rok_z_naglowka(qtbot):
    """Rok okna to rok z nagłówka, nie rok systemowy: domyślny okres to 1 stycznia tego roku
    i koniec roku (albo dziś, gdy rok trwa). Dialog nie wywołuje `exec`, więc test go nie blokuje."""
    from PySide6.QtCore import QDate

    from eliczydlo.gui.screens.ryczalt import _OkresJpkDialog

    dialog = _OkresJpkDialog(2025)
    qtbot.addWidget(dialog)
    assert dialog._od.date() == QDate(2025, 1, 1)
    assert dialog._do.date() == QDate(2025, 12, 31)
    assert "2025" in dialog.windowTitle()
    assert dialog.pierwsze_zlozenie() is False


def test_komunikat_jpk_podaje_cel_zlozenia(tmp_path):
    """LOW 3: po zapisie pliku użytkownik widzi CelZlozenia, tak jak na stronie i w CLI."""
    from eliczydlo.gui.screens.ryczalt import tekst_jpk_zapisany
    from eliczydlo.uslugi.ryczalt import WynikJpkEwp

    wynik = WynikJpkEwp(
        sciezka=tmp_path / "JPK_EWP_2026-01-01_2026-12-31_cel1.xml",
        liczba_wierszy=2,
        suma=Decimal("1250.50"),
        sha256="0" * 64,
        cel_zlozenia=1,
    )
    tekst = tekst_jpk_zapisany(wynik)
    assert "CelZlozenia 1" in tekst
    assert "1250,50" in tekst
    assert "nie został wysłany" in tekst


def test_dialog_korekty_zwraca_nr_kwote_dowod_i_date_wpisu(qtbot):
    """LOW 3: `_KorektaDialog` oddaje nr wpisu bez spacji, kwotę jak wpisano, dowód i datę wpisu.
    Domyślnie wpis jest dzisiejszy (`data_wpisu` to None), a zaznaczenie pola daje podaną datę."""
    from PySide6.QtCore import QDate

    from eliczydlo.gui.screens.ryczalt import _KorektaDialog

    dialog = _KorektaDialog()
    qtbot.addWidget(dialog)
    dialog._nr.setText(" 12 ")
    dialog._kwota.setText("250,50")
    dialog._dowod.setText(" FV/K/1 ")
    assert dialog.nr() == "12"
    assert dialog.kwota() == "250,50"
    assert dialog.dowod() == "FV/K/1"
    assert dialog.data_wpisu() is None
    dialog._wpis_inny.setChecked(True)
    dialog._data_wpisu.setDate(QDate(2026, 3, 2))
    assert dialog.data_wpisu() == date(2026, 3, 2)


def test_dialog_przychodu_zwraca_punkt_z_odmowa_kwote_i_date_wpisu(qtbot):
    """LOW 3: punkt 1b, 4 i 8 są na liście wyboru (odmowa ma wyjść z usługi, nie z okna),
    a kwota i dowód wracają tak, jak wpisano."""
    from PySide6.QtCore import QDate

    from eliczydlo.gui.screens.ryczalt import _PrzychodDialog

    dialog = _PrzychodDialog()
    qtbot.addWidget(dialog)
    for punkt in ("1b", "4", "8"):
        assert dialog._punkt.findData(punkt) >= 0, punkt
    dialog._punkt.setCurrentIndex(dialog._punkt.findData("1b"))
    dialog._kwota.setText("1234,56")
    dialog._dowod.setText(" FV/2026/9 ")
    assert dialog.punkt() == "1b"
    assert dialog.kwota() == "1234,56"
    assert dialog.dowod() == "FV/2026/9"
    assert dialog.data_wpisu() is None
    dialog._wpis_inny.setChecked(True)
    dialog._data_wpisu.setDate(QDate(2026, 3, 2))
    assert dialog.data_wpisu() == date(2026, 3, 2)


def test_dialog_jpk_korekta_domyslnie_wylaczona_i_zwracana(qtbot):
    from eliczydlo.gui.screens.ryczalt import _OkresJpkDialog

    dialog = _OkresJpkDialog(2025)
    qtbot.addWidget(dialog)
    assert dialog.korekta() is False
    dialog._korekta.setChecked(True)
    assert dialog.korekta() is True


def test_przycisk_zeznania_pit28_xml_jest_obok_wydruku(qtbot, watek_gotowy):
    cfg, watek, _sciezka_bazy = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranRyczalt(cfg, watek, stan)
    assert ekran._przycisk_pit28.text() == "Wydruk PIT-28…"
    assert ekran._przycisk_pit28_xml.text() == "Zeznanie PIT-28 (XML)…"
    assert ekran._przycisk_pit28_xml.isEnabled()


def test_zeznanie_pit28_xml_z_okna_zapisuje_plik(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Zeznanie PIT-28 (XML) z okna idzie przez `zeznanie_pit28_ryczalt_xml` i zapisuje plik w `eksport`, który
    przechodzi schemat wzoru. Przychód 10 000 zł w pkt 2b, stawka 12 % (ta sama baza co w testach usługi)."""
    cfg, conn = _zbuduj_baze(tmp_path)
    try:
        _dodaj(conn, kwota="10000", punkt="2b", dowod="FV/1", data_uzyskania=date(2026, 3, 1))
        zasiej_zus_wlasciciela(conn, rok=2026)
        uslugi_podatki.zapisz_dane_pit36(cfg, conn, 2026, adres=_ADRES, malzonek=None)
    finally:
        conn.close()

    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
        ekran = EkranRyczalt(cfg, watek, stan)
        qtbot.addWidget(ekran)
        monkeypatch.setattr(_PitDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(_PitDialog, "rok", lambda self: "2026")

        with pomost_zadan.czekaj_na(qtbot, _POL_PIT28_XML, timeout=10000):
            ekran._pit28_xml()
    finally:
        watek.zatrzymaj()
        watek.wait()

    plik = cfg.sciezka("eksport") / "2026-pit28.xml"
    assert plik.is_file()
    assert WalidatorXSD(XSD_DIR / pit28_xml.PLIK_XSD).waliduj(plik.read_bytes()).ok
