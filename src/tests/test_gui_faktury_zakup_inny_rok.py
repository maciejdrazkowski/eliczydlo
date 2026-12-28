"""Wycofanie dostawy art. 17 w innym roku niż zakup, na ekranie Faktury zakupu.

Usługa odmawia bez potwierdzenia. Okno nie pokazuje wtedy błędu, tylko pyta właściciela i na „Tak” ponawia to samo
wycofanie z potwierdzeniem, a na „Nie” nic nie wysyła. Wywołanie `_blad` z gałęzi odmowy idzie bezpośrednio, bez
kolejki zadań; kontekst powłoki i wysyłka są podmienione, żeby test nie zależał od wątku."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.faktury_zakup import _POL_WYCOFAJ_DOSTAWE_ART17, EkranFakturyZakupu
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy

NIP_A = "1111111111"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A, "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek zbudowany, nieuruchomiony: `run` nie startuje, a sygnały są gotowe po konstruktorze."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Rodzic z `kontekst_powloki`. Trzyma go osobny fixture, bo ekran jest jego dzieckiem w C++: gdyby rodzic
    zniknął z zakresu, Qt skasowałby ekran przed testem."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranFakturyZakupu:
    e = EkranFakturyZakupu(
        cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"), parent=okno_z_powloka
    )
    qtbot.addWidget(e)
    return e


def _odmowa_innego_roku() -> NieprawidloweDaneError:
    return NieprawidloweDaneError(
        "Storno z 2027-01-05 wpadnie w inny rok (2027) niż zakup z faktury DE-0001 (KPiR 2026). Nic nie wycofano.",
        kod="rejestr_vat.dostawa_art17_inny_rok",
    )


@pytest.fixture
def wycofanie_odrzucone(ekran, monkeypatch):
    """Pierwsze wycofanie zostało wysłane i usługa odmówiła: ekran trzyma je do potwierdzenia właściciela."""
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *_a, **_k: None)
    ekran._wyslij_wycofanie(7, "2027-01-05", "błędna kwota")
    return ekran


def test_tak_w_oknie_ponawia_wycofanie_z_potwierdzeniem_innego_roku(wycofanie_odrzucone, monkeypatch):
    ekran = wycofanie_odrzucone
    ponowienia: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran, "_wyslij_wycofanie", lambda *a, **k: ponowienia.append((a, k)))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes))

    ekran._blad(_POL_WYCOFAJ_DOSTAWE_ART17, _odmowa_innego_roku())

    assert ponowienia == [((7, "2027-01-05", "błędna kwota"), {"potwierdzam_inny_rok": True})]
    assert ekran._wycofanie_czeka is None


def test_nie_w_oknie_nic_nie_wysyla(wycofanie_odrzucone, monkeypatch):
    ekran = wycofanie_odrzucone
    ponowienia: list[tuple[tuple, dict]] = []
    monkeypatch.setattr(ekran, "_wyslij_wycofanie", lambda *a, **k: ponowienia.append((a, k)))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.No))

    ekran._blad(_POL_WYCOFAJ_DOSTAWE_ART17, _odmowa_innego_roku())

    assert ponowienia == []
    assert ekran._wycofanie_czeka is None
