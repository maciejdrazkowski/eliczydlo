"""Panel „Zeznanie PIT-36 XML” na ekranie Podatki.

Prawdziwy `WatekBazy` i prawdziwe usługi: przycisk zapisu pokazuje odmowę, gdy
brak danych zeznania (adres z tabeli 0120), a wpisana ulga pojawia się na liście
i w bazie (migracja 0122). Okno niczego nie liczy, więc test sprawdza, że pokazuje
dokładnie to, co zwróciła usługa."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from pathlib import Path

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_pit36_xml
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy

_ADRES = "ul. Testowa 1, 00-001 Testowo"


def _cfg(tmp_path: Path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1990, 1, 1)},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {"kod_urzedu_skarbowego": "0202"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _ekran(qtbot, tmp_path: Path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    ekran = EkranPodatki(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    return cfg, watek, ekran


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _bez_okna_bledu(monkeypatch) -> list[str]:
    """Odmowa otwiera okno domeny; w teście zapisujemy tekst zamiast modalnego okna."""
    okna: list[str] = []
    monkeypatch.setattr(dialogi_pit36_xml, "pokaz_blad_domenowy", lambda _rodzic, blad: okna.append(str(blad)))
    return okna


def test_przycisk_bez_danych_zeznania_pokazuje_odmowe_i_nie_zapisuje_pliku(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    okna = _bez_okna_bledu(monkeypatch)
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    assert panel._przycisk.text() == "Zapisz XML PIT-36 za rok"
    assert panel._wydruk.isHidden()

    panel._selektor_rok.setValue(2026)
    panel._przycisk.click()
    qtbot.waitUntil(lambda: panel._przycisk.isEnabled(), timeout=10000)
    assert okna, "odmowa domeny powinna dojść do okna"

    plik = cfg.sciezka("biezace") / "2026" / "deklaracje" / "2026-pit36.xml"
    assert not plik.exists()
    assert "Plik XML nie powstał" in panel._komunikat.text()
    assert panel._przycisk.isEnabled()


def test_dodana_ulga_pojawia_sie_na_liscie_i_w_bazie(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    _bez_okna_bledu(monkeypatch)
    cfg, watek, ekran = _ekran(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    panel = ekran.panel_xml_pit36
    panel._selektor_rok.setValue(2026)
    panel._rodzaj.setCurrentText("dziecko")
    panel._pola["imie"].setText("Jan")
    panel._pola["nazwisko"].setText("Testowy")
    panel._pola["data_urodzenia"].setText("2015-05-01")
    panel._pola["miesiace"].setText("12")

    panel._dodaj.click()
    # Zapis ulgi odświeża listę odczytem z bazy (osobne wywołanie na wątku).
    qtbot.waitUntil(lambda: "Jan Testowy" in panel._ulgi.toPlainText(), timeout=10000)

    assert "Dzieci do ulgi na dzieci: 1" in panel._ulgi.toPlainText()
