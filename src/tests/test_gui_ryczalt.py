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

    ekran = EkranRyczalt(cfg, watek)
    qtbot.waitUntil(lambda: ekran._tabela.rowCount() == 1, timeout=5000)
    assert ekran._tabela.item(0, 3).text() == "1"
    assert ekran._tabela.item(0, 4).text() == "17 %"
    assert ekran._tabela.item(0, 6).text() == "FV/2026/1"
    assert "Wpisów: 1" in ekran._suma.text()
