"""Ekran JPK_KR_PD: przycisk potwierdzenia zakresu spółki.

Zakres (załącznik nr 3) potwierdza się wyłącznie po wybraniu
okresu. Bez okresu przycisk jest wyłączony, a kliknięcie nie wysyła żadnego
zlecenia do bazy, więc nie zapisuje nic w dzienniku.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QMessageBox, QWidget

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.screens.jpk_kr_pd import EkranJpkKrPd
from eliczydlo.gui.watek_bazy import WatekBazy

NIP_A = "1111111111"


@pytest.fixture
def cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": NIP_A, "forma_prawna": "sp_zoo"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek(cfg, tmp_path, qapp) -> WatekBazy:
    """Wątek zbudowany, nieuruchomiony: zlecenia nie idą do bazy."""
    return WatekBazy(cfg, tmp_path / "test.db")


@pytest.fixture
def okno_z_powloka(qtbot) -> QWidget:
    """Namiastka `OknoGlowne` z atrybutem `kontekst_powloki`. Osobna fixtura,
    żeby rodzic żył tyle co ekran (jak w `test_gui_rachunki_bankowe_blad_zalegly`)."""
    rodzic = QWidget()
    qtbot.addWidget(rodzic)
    rodzic.kontekst_powloki = KontekstPowloki(NIP_A, rodzic)
    return rodzic


@pytest.fixture
def ekran(qtbot, cfg, watek, okno_z_powloka) -> EkranJpkKrPd:
    e = EkranJpkKrPd(cfg, watek, parent=okno_z_powloka)
    qtbot.addWidget(e)
    return e


def test_przycisk_zakresu_wylaczony_bez_okresu(ekran):
    assert ekran._okres_id is None
    assert not ekran._przycisk_zakres.isEnabled()


def test_przycisk_zakresu_wlaczany_po_wyborze_okresu(ekran, monkeypatch):
    # Prawdziwa ścieżka: combo z okresem, wybór okresu woła `_okres_wybrany`.
    # Odświeżenie stanu (usługi, baza) wyłączone, bo sprawdzamy tylko przycisk.
    monkeypatch.setattr(ekran, "_odswiez_stan", lambda okres_id: None)
    ekran._wybor_okresu.addItem("— wybierz okres —", None)
    ekran._wybor_okresu.addItem("2026", 7)
    ekran._wybor_okresu.setCurrentIndex(1)
    assert ekran._okres_id == 7
    assert ekran._przycisk_zakres.isEnabled()

    ekran._wybor_okresu.setCurrentIndex(0)
    assert ekran._okres_id is None
    assert not ekran._przycisk_zakres.isEnabled()


def test_pytanie_o_zakres_nie_wymienia_cit_estonskiego(ekran, monkeypatch):
    # CIT estoński program wykrywa z kartoteki sam, więc pytanie o zakres go nie wymienia.
    pytania: list[str] = []

    def pytanie(_rodzic, _tytul, tekst, *_a, **_k):
        pytania.append(tekst)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", pytanie)
    wyslane: list[object] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))
    ekran._okres_id = 7
    ekran._potwierdz_zakres()
    assert len(pytania) == 1
    assert "CIT estoński" not in pytania[0]
    assert "Załącznika nr 3" in pytania[0]
    assert wyslane == []


def test_potwierdz_zakres_bez_okresu_nie_wysyla_zlecenia(ekran, monkeypatch):
    wyslane: list[object] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))
    ekran._okres_id = None
    ekran._potwierdz_zakres()
    assert wyslane == []
