"""Okno: „Ustawienia firmy” (zmiana danych w CEIDG i NIP-8) oraz ekran „Podatki lokalne”.

Oba przyciski wołają te same polecenia co strona i CLI, więc test sprawdza SKUTEK w bazie
(wpis w dzienniku, wiersz raty), a nie stan widżetu.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import json
from datetime import date

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db, dziennik
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import centrum_ustawienia_firmy as ekran_ustawien
from eliczydlo.gui.screens.podatki_lokalne import EkranPodatkiLokalne
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "regon": "123456789", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "email": ""},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14), "status_vat": "czynny"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def watek(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    conn.close()
    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _daty_zmian(sciezka) -> list[str]:
    conn = db.polacz(sciezka)
    try:
        return [
            json.loads(w["dane_po"])["data_zmiany"]
            for w in dziennik.wpisy(conn)
            if w["operacja"] == "podmiot.zmiana_danych"
        ]
    finally:
        conn.close()


def _liczba_rat(sciezka) -> int:
    conn = db.polacz(sciezka)
    try:
        return conn.execute("SELECT COUNT(*) FROM podatek_lokalny_rata").fetchone()[0]
    finally:
        conn.close()


def test_zmiana_danych_w_ustawieniach_firmy_wpisuje_dzien_w_dzienniku(qtbot, watek, monkeypatch):
    cfg, watek_, sciezka = watek
    monkeypatch.setattr(ekran_ustawien.QMessageBox, "information", lambda *_a, **_k: None)
    ekran = ekran_ustawien.EkranCentrumUstawieniaFirmy(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._pole_dzien_zmiany.setText("2027-03-03")

    ekran._zapisz_zmiane_danych()

    # Termin 7 dni liczy się od dnia z pola, a nie od dzisiaj: sprawdzamy dzień zapisany w dzienniku.
    qtbot.waitUntil(lambda: _daty_zmian(sciezka) == ["2027-03-03"], timeout=5000)


def test_podatki_lokalne_zapisuja_rate_z_ekranu(qtbot, watek):
    cfg, watek_, sciezka = watek
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rok.setValue(2027)
    ekran._raty.setPlainText("15.05.2027;1234,56")

    ekran._zapisz()

    qtbot.waitUntil(lambda: _liczba_rat(sciezka) == 1, timeout=5000)


def test_korekta_znika_po_zmianie_roku_podatku_i_dokumentu(qtbot, watek):
    """Zaznaczona korekta dotyczy jednej decyzji (podatek za rok i dokument). Po zmianie któregokolwiek z tych pól
    zaznaczenie z poprzedniej decyzji zostaje odznaczone, zanim właściciel zapisze nową.
    MUTACJA: usuń `self._korekta.setChecked(False)` z `_decyzja_zmieniona` albo przywróć `valueChanged` na samo
    `odswiez_stan` — test czerwienieje."""
    cfg, watek_, _ = watek
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rok.setValue(2027)

    for zmiana in (
        lambda: ekran._rok.setValue(2028),
        lambda: ekran._podatek.setCurrentIndex((ekran._podatek.currentIndex() + 1) % ekran._podatek.count()),
        lambda: ekran._dokument.setCurrentIndex((ekran._dokument.currentIndex() + 1) % ekran._dokument.count()),
    ):
        ekran._korekta.setChecked(True)
        zmiana()
        assert ekran._korekta.isChecked() is False


def test_korekta_znika_po_zmianie_podmiotu(qtbot, watek):
    """Korekta z poprzedniego podmiotu nie zostaje zaznaczona po przełączeniu firmy.
    MUTACJA: usuń `self._korekta.setChecked(False)` z `_podmiot_zmieniony` — test czerwienieje."""
    cfg, watek_, _ = watek
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._korekta.setChecked(True)

    ekran._podmiot_zmieniony("1234567890")

    assert ekran._korekta.isChecked() is False


def _ustania(sciezka) -> list[tuple[str, int]]:
    conn = db.polacz(sciezka)
    try:
        return [
            tuple(w)
            for w in conn.execute("SELECT podatek, od_roku FROM podatek_lokalny_koniec ORDER BY podatek").fetchall()
        ]
    finally:
        conn.close()


def test_przycisk_ustania_pyta_o_podatek_i_rok_a_po_tak_zapisuje(qtbot, watek, monkeypatch):
    """Zapis ustania w oknie wymaga potwierdzenia z nazwą podatku i rokiem. Po „Tak” wiersz trafia do bazy
    i okno pokazuje zapisane ustanie. Przed poprawką przycisk zapisywał bez pytania, więc `pytania` było puste."""
    cfg, watek_, sciezka = watek
    pytania: list[str] = []

    def pytanie(_rodzic, _tytul, tekst, *_a, **_k):
        pytania.append(tekst)
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", pytanie)
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: None)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rok.setValue(2026)

    ekran._przycisk_koniec.click()

    qtbot.waitUntil(lambda: _ustania(sciezka) == [("nieruchomosci", 2027)], timeout=5000)
    assert len(pytania) == 1
    assert "podatek od nieruchomości" in pytania[0]
    assert "2027" in pytania[0]
    qtbot.waitUntil(lambda: "2027" in ekran._konce.text(), timeout=5000)


def test_przycisk_ustania_bez_potwierdzenia_nic_nie_wysyla(qtbot, watek, monkeypatch):
    """Odpowiedź „Nie” w potwierdzeniu nie wysyła zlecenia do watku i nie zostawia wiersza w bazie.
    Przed poprawką zlecenie szło od razu, więc identyfikator zlecenia był na liście."""
    cfg, watek_, sciezka = watek
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.No)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    wyslane: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **_k: wyslane.append(a))

    ekran._przycisk_koniec.click()

    assert "podatki_lokalne.koniec" not in [a[1] for a in wyslane if len(a) > 1]
    assert _ustania(sciezka) == []


def test_okno_pokazuje_zapisane_ustanie_i_cofa_je(qtbot, watek, monkeypatch):
    """Zapisane ustanie widać w oknie („Zapisane ustania obowiązku: …”), a przycisk „Cofnij” kasuje wiersz
    i wraca do „brak”. Przed poprawką okno nie pokazywało ustania wcale."""
    cfg, watek_, sciezka = watek
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *_a, **_k: None)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    ekran._rok.setValue(2026)

    ekran._przycisk_koniec.click()
    qtbot.waitUntil(lambda: "2027" in ekran._konce.text(), timeout=5000)

    ekran._przycisk_cofnij_koniec.click()
    qtbot.waitUntil(lambda: _ustania(sciezka) == [], timeout=5000)
    qtbot.waitUntil(lambda: "brak" in ekran._konce.text(), timeout=5000)

