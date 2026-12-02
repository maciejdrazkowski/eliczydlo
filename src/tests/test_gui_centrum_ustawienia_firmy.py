"""Ekran „Centrum systemu > Ustawienia firmy".
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
from PySide6.QtCore import Qt

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens.centrum_ustawienia_firmy import EkranCentrumUstawieniaFirmy
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {
                "nazwa": "Testowa Firma",
                "nip": NIP_TESTOWY,
                "regon": "123456789",
                # zdanie o zakresie pól zależy od formy prawnej
                # (`_ZAKRES_POL`), więc ekran jej wymaga.
                "forma_prawna": "jdg",
            },
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "email": ""},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "czynny"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_pola_puste_pokazuja_ze_nie_ustawiono_w_config(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._pola["firma.nazwa"].text() == "Testowa Firma"
    # `firma.adres` puste w config.toml -> pole puste, placeholder mówi
    # wprost "Nie ustawiono w config.toml" (zasada programu, kontrakt
    # "Stan pusty") — NIGDY wartość zastępcza.
    assert ekran._pola["firma.adres"].text() == ""
    assert "Nie ustawiono" in ekran._pola["firma.adres"].placeholderText()


def test_zmiana_pola_bez_potwierdzenia_nic_nie_zapisuje(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Brak zmian -> `Zapisz zmiany` nie wysyła żadnego polecenia (nie ma
    czego zapisywać)."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)
    # `QMessageBox.information` (statyczna) jest łapana globalnie przez
    # `zapadka_okien_bledu`.

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._przycisk_zapisz.click()  # brak zmian -> tylko QMessageBox.information

    assert not any(
        id_zadania == "centrum_ustawienia_firmy_zapisz"
        for id_zadania, _ in pomost_zadan.wyniki
    )


def test_zapis_zmiany_zwraca_tekst_do_recznego_wklejenia_bez_dotykania_pliku(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Kontrakt: program NIGDY nie zapisuje `config.toml` sam — po
    potwierdzeniu dostaje gotowy tekst do ręcznego wklejenia, a plik
    zostaje nietknięty (precedens `core.sekrety.zaszyfruj_haslo_p12`)."""
    from eliczydlo.gui.screens import centrum_ustawienia_firmy as ekran_modul
    from PySide6.QtWidgets import QDialog

    cfg, watek = watek_gotowy
    ekran = EkranCentrumUstawieniaFirmy(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._pola["firma.adres"].setText("ul. Testowa 1, 00-001 Warszawa")

    monkeypatch.setattr(
        ekran_modul._PotwierdzZapisDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    wynik_dialogi = []
    monkeypatch.setattr(
        ekran_modul._DoRecznegoWklejeniaDialog,
        "exec",
        lambda self: wynik_dialogi.append(self) or QDialog.DialogCode.Accepted,
    )

    sciezka_config = cfg.katalog_glowny / "config.toml"
    assert not sciezka_config.exists()

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran._przycisk_zapisz.click()

    assert len(wynik_dialogi) == 1
    # `uslugi.ustawienia._wpis_do_wklejenia` grupuje po SEKCJI TOML
    # (`[firma]` + `adres = "..."`), nie po kluczu `"sekcja.pole"` wprost
    # — tak samo wygląda ręczny wpis do `secrets.toml` w
    # `core.sekrety.zaszyfruj_haslo_p12`.
    tekst = wynik_dialogi[0]._tekst.toPlainText()
    assert "[firma]" in tekst
    assert 'adres = "ul. Testowa 1, 00-001 Warszawa"' in tekst
    # Plik NADAL nie istnieje — usługa zwróciła tekst, nie zapisała pliku.
    assert not sciezka_config.exists()
