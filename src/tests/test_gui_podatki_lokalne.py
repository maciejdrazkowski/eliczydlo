"""Okno: ekran „Podatki lokalne”, usunięcie wpisu z ratami. Wpis wybiera się z listy wpisów wybranego roku,
a pytanie przed usunięciem nazywa podatek, rok i liczbę rat. Przycisk woła tę samą usługę co strona i CLI.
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


def _czekaj_na_stan(qtbot, ekran, rok: int = 2027) -> None:
    """Okno czyta wpisy wybranego roku, a otwiera się na bieżącym, więc test ustawia rok decyzji przed prośbą o stan.
    Stan przychodzi z wątku: lista wpisów albo napis „nie ma wpisanej decyzji” jest już w oknie."""
    ekran._rok.setValue(rok)
    ekran.odswiez_stan()
    qtbot.waitUntil(lambda: ekran._wynik.toPlainText() != "", timeout=5000)


def test_usuniecie_z_okna_zdejmuje_wpis_i_raty(qtbot, watek, monkeypatch):
    cfg, watek_, sciezka = watek
    _wpisz_decyzje(cfg, sciezka)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    _czekaj_na_stan(qtbot, ekran)
    qtbot.waitUntil(lambda: ekran._wybor_wpisu.count() == 1, timeout=5000)
    monkeypatch.setattr(ekran_modul.QMessageBox, "question", lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.Yes)

    ekran._wybor_wpisu.setCurrentIndex(0)
    ekran._usun()

    qtbot.waitUntil(lambda: _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_decyzja") == 0, timeout=5000)
    assert _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_rata") == 0


def test_pytanie_przed_usunieciem_nazywa_podatek_rok_i_rate(qtbot, watek, monkeypatch):
    """Pytanie podaje podatek, rok i liczbę rat, a nie sam numer. Odpowiedź „Nie” nic nie rusza."""
    cfg, watek_, sciezka = watek
    _wpisz_decyzje(cfg, sciezka)
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    _czekaj_na_stan(qtbot, ekran)
    qtbot.waitUntil(lambda: ekran._wybor_wpisu.count() == 1, timeout=5000)
    pytania: list[str] = []

    def nie(*args, **_kwargs):
        pytania.append(args[2])
        return ekran_modul.QMessageBox.StandardButton.No

    monkeypatch.setattr(ekran_modul.QMessageBox, "question", nie)
    ekran._wybor_wpisu.setCurrentIndex(0)
    ekran._usun()

    assert len(pytania) == 1
    assert "podatek od nieruchomości" in pytania[0]
    assert "rok 2027" in pytania[0]
    assert "rat: 2" in pytania[0]
    assert _liczba(sciezka, "SELECT count(*) FROM podatek_lokalny_decyzja") == 1


def test_bez_wpisow_usuniecie_jest_nieaktywne(qtbot, watek):
    cfg, watek_, _sciezka = watek
    ekran = EkranPodatkiLokalne(cfg, watek_)
    qtbot.addWidget(ekran)
    _czekaj_na_stan(qtbot, ekran)

    assert "nie ma wpisanej decyzji" in ekran._wynik.toPlainText()
    assert not ekran._przycisk_usun.isEnabled()
