"""Okno „Księgi > Obroty i salda”: nieudany odczyt zestawienia nie zostawia danych poprzedniego okresu.

Zestawienie czytane jest przez wątek bazy, a tu wątek stoi bez uruchomienia: sprawdzamy stan okna po błędzie,
a nie wynik usługi. Zestawienie dla okna to zwykły obiekt z polami, które czyta `_pokaz`.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import ksiegi_obroty_salda as obroty_modul
from eliczydlo.gui.screens.ksiegi_obroty_salda import EkranObrotySalda
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Spółka", "nip": NIP_TESTOWY, "forma_prawna": "sp_zoo"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2027, 1, 1)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _wiersz_konta(numer: str) -> SimpleNamespace:
    return SimpleNamespace(
        konto_numer=numer,
        konto_nazwa="Konto testowe",
        bo_wn="0,00",
        bo_ma="0,00",
        obroty_wn="100,00",
        obroty_ma="0,00",
        saldo_wn="100,00",
        saldo_ma="0,00",
        obroty_wn_okres="100,00",
        obroty_ma_okres="0,00",
    )


def test_blad_odczytu_zestawienia_czysci_tabele_i_etykiete_okresu(qtbot, cfg, tmp_path, monkeypatch):
    """Zestawienie za okres 2027 jest w tabeli; odczyt wybranego okresu kończy się błędem. Tabela i etykieta
    okresu nie mogą pokazywać 2027 pod wyborem, który już nie ma danych. Panel szczegółów też jest pusty."""
    monkeypatch.setattr(obroty_modul, "pokaz_blad_domenowy", lambda _rodzic, _wyjatek: None)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    ekran = EkranObrotySalda(cfg, watek)
    qtbot.addWidget(ekran)
    zestawienie = SimpleNamespace(
        okres_nazwa="2027",
        na_dzien=date(2027, 12, 31),
        wiersze=(_wiersz_konta("130"), _wiersz_konta("220")),
        sumy=None,
        zgadza_sie=True,
        ostrzezenie="Okres „2026” nie jest zamknięty. Bilans otwarcia niesie wtedy saldo kont wynikowych z tamtego roku.",
    )
    ekran._pokaz(zestawienie)
    assert ekran._tabela.rowCount() == 2
    assert ekran._etykieta_ostrzezenie.text() == zestawienie.ostrzezenie

    ekran._blad(obroty_modul._POL_OBROTY, RuntimeError("Nie udało się odczytać obrotów."))

    assert ekran._tabela.rowCount() == 0
    assert ekran._wiersze == ()
    assert ekran._etykieta_okres.text() == "Okres obrotowy: —"
    assert ekran._etykieta_stan.text() == "Nie udało się wczytać zestawienia."
    assert ekran._etykieta_ostrzezenie.text() == ""
