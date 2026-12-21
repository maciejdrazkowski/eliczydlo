"""Ekran „Faktura zaliczkowa i rozliczeniowa” (ZAL i ROZ) w oknie.

Lista „Tryb VAT” zaczyna się od pustej pozycji, bo tryb decyduje o JPK_V7M i program
nie wybiera go za użytkownika. Pusty wybór to odmowa z domeny (`przygotuj_dane_faktury`),
która pada PRZED rezerwacją numeru. Wybrany tryb okno przekazuje do adaptera bez zmian.
`EkranFakturyZaliczkowej` nie ma własnej logiki trybu, więc test (b) podstawia adapter
atrapą: prawdziwe wystawienie ZAL poszłoby do KSeF.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

from eliczydlo.bledy import FakturyError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.faktury_zaliczkowe import EkranFakturyZaliczkowej
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from tests.conftest import wstaw_rachunek_wlasny_domyslny

# Suma kontrolna NIP-u jest poprawna (wagi 6,5,7,2,3,4,5,6,7: suma 45, reszta 1).
_NABYWCA_NIP = "1111111111"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "kowalski.example Jan Kowalski",
                "nip": "1122003017",
                "forma_prawna": "jdg",
            },
            "podatnik": {"imie": "Jan", "nazwisko": "Kowalski"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {
                "biezace": "biezace",
                "eksport": "eksport",
                "baza_danych": "test.db",
            },
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {
                "srodowisko_domyslne": "test",
                "srodowiska": {"test": {"base_url": "https://mock-ksef.test/api/v2"}},
            },
            "podatki": {"nip_pracodawcow": []},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    # Remanent i rachunek są zapisane przed startem wątku, tak jak w oknie faktur sprzedaży.
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    wstaw_rachunek_wlasny_domyslny(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _ekran(qtbot, cfg, watek) -> EkranFakturyZaliczkowej:
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    ekran = EkranFakturyZaliczkowej(cfg, watek, stan)
    qtbot.addWidget(ekran)
    return ekran


def _wypelnij_zaliczke(ekran: EkranFakturyZaliczkowej) -> None:
    """Komplet pól ZAL poza trybem VAT, żeby jedyną przyczyną odmowy był tryb."""
    ekran._nip.setText(_NABYWCA_NIP)
    ekran._nazwa.setText("Nabywca Testowy")
    ekran._adres_l1.setText("ul. Nabywcy 5")
    ekran._adres_l2.setText("00-002 Testowo")
    ekran._sprzedawca_l1.setText("ul. Testowa 1")
    ekran._sprzedawca_l2.setText("00-001 Testowo")
    ekran._miejsce.setText("Warszawa")
    ekran._data_wystawienia.setText("2026-08-25")
    ekran._pozycja_nazwa.setText("Projekt")
    ekran._pozycja_cena.setText("3000,00")
    ekran._kwota_zaplaty.setText("1230,00")
    ekran._stawka_zaliczki.setText("23")
    ekran._data_otrzymania.setText("2026-08-25")


def test_pusty_tryb_vat_odmawia_w_oknie_przed_numerem(
    qtbot, watek_gotowy, zapadka_okien_bledu
):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    assert ekran._tryb_vat.currentText() == ""

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert "tryb VAT" in zapadka_okien_bledu[0].tekst
    assert ekran._przycisk_wystaw.isEnabled() is True
    # Odmowa pada przed `zarezerwuj_numer`, więc w bazie nie ma żadnego wiersza faktury.
    assert watek.conn.execute("SELECT COUNT(*) FROM faktura_sprzedazy").fetchone()[0] == 0


@pytest.mark.parametrize("tryb", ["vat", "zwolniony_113"])
def test_wybrany_tryb_vat_przekazuje_wartosc_do_adaptera(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch, tryb
):
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._tryb_vat.setCurrentText(tryb)

    zebrane: list[dict] = []

    def atrapa(cfg, conn, **kwargs):
        zebrane.append(kwargs)
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert len(zebrane) == 1
    assert zebrane[0]["rodzaj"] == "ZAL"
    assert zebrane[0]["pola"]["tryb_vat"] == tryb


def test_okno_nie_podstawia_daty_wystawienia_za_date_sprzedazy_zaliczki(
    qtbot, watek_gotowy, zapadka_okien_bledu, monkeypatch
):
    """Puste pole sprzedaży idzie do adaptera puste, a data otrzymania z formularza idzie bez zmian.
    Sprzedaż zaliczki (P_6) wyznacza adapter z daty otrzymania, a nie okno z daty wystawienia."""
    cfg, watek = watek_gotowy
    ekran = _ekran(qtbot, cfg, watek)
    _wypelnij_zaliczke(ekran)
    ekran._data_otrzymania.setText("2026-08-20")

    zebrane: list[dict] = []

    def atrapa(cfg, conn, **kwargs):
        zebrane.append(kwargs)
        raise FakturyError("atrapa adaptera: wystawienie zatrzymane przed KSeF")

    monkeypatch.setattr(polecenia, "wystaw_zaliczke_z_formularza", atrapa)

    ekran._przycisk_wystaw.click()

    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)
    assert len(zebrane) == 1
    assert zebrane[0]["pola"]["data_sprzedazy"] == ""
    assert zebrane[0]["data_otrzymania"] == "2026-08-20"
