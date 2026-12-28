"""Okno: ekran „Podatki lokalne”, usunięcie wpisu z ratami. Przycisk woła tę samą usługę co strona i CLI,
więc test sprawdza SKUTEK w bazie (zniknięcie wpisu i rat), a odmowa wraca przez `router_bledow`.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.
"""

from __future__ import annotations

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import podatki_lokalne as ekran_modul
from eliczydlo.gui.screens.podatki_lokalne import EkranPodatkiLokalne
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import podatki_lokalne as uslugi_pl
from tests.conftest import NIP_TESTOWY, kontekst_testowy

RATY = "15.05.2027;1234,56\n15.09.2027;1234,56"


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


def _wpisz_decyzje(cfg, sciezka) -> int:
    conn = db.polacz(sciezka)
    try:
        decyzja = uslugi_pl.zapisz_decyzje(
            cfg, conn, 2027, "nieruchomosci", "decyzja", RATY, kontekst=kontekst_testowy("podatki lokalne: okno")
        )
    finally:
        conn.close()
    return decyzja.id


def _liczba(sciezka, zapytanie: str) -> int:
    conn = db.polacz(sciezka)
    try:
        return conn.execute(zapytanie).fetchone()[0]
    finally:
        conn.close()


def test_usuniecie_z_okna_zdejmuje_wpis_i_raty(qtbot, watek, monkeypatch):
    cfg, watek_, sciezka = watek
    numer = _wpisz_decyzje(cfg, sciezka)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(ekran_modul.QMessageBox, "question", lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.Yes)

    ekran._numer_wpisu.setValue(numer)
    ekran._usun()

    qtbot.waitUntil(lambda: _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_decyzja") == 0, timeout=5000)
    assert _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_rata") == 0


def test_odmowa_usuniecia_zostawia_przycisk_do_ponowienia(qtbot, watek, monkeypatch):
    """Numer, którego nie ma, wraca jako odmowa przez `router_bledow` i nie rusza bazy. Przycisk dalej działa:
    po poprawnym numerze usunięcie przechodzi bez ponownego otwierania okna."""
    cfg, watek_, sciezka = watek
    numer = _wpisz_decyzje(cfg, sciezka)
    bledy = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek))
    monkeypatch.setattr(ekran_modul.QMessageBox, "question", lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.Yes)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)

    ekran._numer_wpisu.setValue(numer + 1000)
    ekran._usun()

    qtbot.waitUntil(lambda: len(bledy) == 1, timeout=5000)
    assert bledy[0].kod == "podatek_lokalny.brak_decyzji"
    assert _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_decyzja") == 1
    assert ekran._przycisk_usun.isEnabled()

    ekran._numer_wpisu.setValue(numer)
    ekran._usun()

    qtbot.waitUntil(lambda: _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_decyzja") == 0, timeout=5000)
