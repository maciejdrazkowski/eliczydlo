"""Ekran „Podatki > Ryczałt" okna: odczyt ewidencji roku przez wątek bazy
pokazuje wpisy z bazy. Dialogi dopisania i JPK nie są tu klikane; ich wołanie
to te same adaptery co strona (`tests/web/test_web_ryczalt.py`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens.ryczalt import EkranRyczalt
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.podatki import profil as podatki_profil
from eliczydlo.uslugi import ryczalt as uslugi_ryczalt
from tests.conftest import kontekst_testowy, oznacz_podmiot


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
    assert ekran._tabela.item(0, 4).text() == "17 %"
    assert ekran._tabela.item(0, 6).text() == "FV/2026/1"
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
    assert ekran._tabela.item(0, 6).text() == "FV/2026/1"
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
