"""Okno główne: miesiąc z nagłówka obowiązuje wszystkie ekrany miesięczne.

Okno na JDG, miesiąc listopad 2026, widoczny ekran Bank. Klik ‹ przesuwa miesiąc na
październik: Bank dostaje go od razu, a ukryty ekran Podatki nie czyta niczego, dopóki
nie zostanie otwarty. Po wejściu czyta za październik dokładnie raz.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui.okno_glowne import _POL_KSIEGA, _POL_PULPIT, OknoGlowne  # noqa: E402
from eliczydlo.gui.screens.bank import EkranBank  # noqa: E402
from eliczydlo.gui.screens.podatki import EkranPodatki  # noqa: E402
from eliczydlo.gui.stan_aplikacji import StanAplikacji  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow  # noqa: E402


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2025, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


@pytest.fixture
def okno_jdg(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    try:
        db.migruj(conn)
        zasiej_zbieg_tytulow(conn)
        oznacz_podmiot(conn)
    finally:
        conn.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()

    stan = StanAplikacji(srodowisko_domyslne="test")
    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT):
        okno = OknoGlowne(cfg, watek, stan)
        qtbot.addWidget(okno)
    yield okno
    watek.zatrzymaj()
    watek.wait()


def test_klik_wstecz_zmienia_miesiac_na_wszystkich_ekranach(okno_jdg, monkeypatch):
    okno = okno_jdg
    okresy_banku: list[str] = []
    odczyty_podatkow: list[str] = []

    ustaw_okres_banku = EkranBank.ustaw_okres

    def ustaw_okres_w_banku(self, okres: str) -> None:
        okresy_banku.append(okres)
        ustaw_okres_banku(self, okres)

    monkeypatch.setattr(EkranBank, "ustaw_okres", ustaw_okres_w_banku)

    odswiez_podatkow = EkranPodatki.odswiez

    def odswiez_w_podatkach(self) -> None:
        odczyty_podatkow.append(okno._okres)
        odswiez_podatkow(self)

    monkeypatch.setattr(EkranPodatki, "odswiez", odswiez_w_podatkach)

    okno._zmien_okres("2026-11")
    okno._pokaz_ekran("bank")
    okno._naglowek.przycisk_wstecz.click()

    assert okno._okres == "2026-10"
    assert okresy_banku[-1] == "2026-10"
    assert odczyty_podatkow == []

    okno._pokaz_ekran("podatki")
    assert odczyty_podatkow == ["2026-10"]


def test_zmiana_roku_w_naglowku_odswieza_ksiege_za_nowy_rok_w_obie_strony(okno_jdg, qtbot, pomost_zadan):
    """Strzałka przez granicę roku (2026-12 → 2027-01 → 2026-12) ma przestawić Księgę na rok nagłówka.
    Samo oznaczenie ekranów miesięcznych tego nie robi: Księga i Pulpit czytają rok z okna."""
    okno = okno_jdg
    assert okno._ekran_ksiega is not None
    okno._zmien_okres("2026-12")
    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, _POL_KSIEGA):
        okno._zmien_okres("2027-01")
    assert okno._okres == "2027-01"
    assert okno._ekran_ksiega._rok == 2027

    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT, _POL_KSIEGA):
        okno._zmien_okres("2026-12")
    assert okno._okres == "2026-12"
    assert okno._ekran_ksiega._rok == 2026


def test_po_zapisie_widoczny_ekran_czyta_a_ukryty_czeka(okno_jdg, qtbot, pomost_zadan, monkeypatch):
    """Po zapisie widoczny ekran czyta od razu, ekran ukryty zostaje oznaczony do odczytu przy wejściu."""
    okno = okno_jdg
    odczyty: list[str] = []
    odswiez_podatkow = EkranPodatki.odswiez

    def odswiez_w_podatkach(self) -> None:
        odczyty.append("podatki")
        odswiez_podatkow(self)

    monkeypatch.setattr(EkranPodatki, "odswiez", odswiez_w_podatkach)
    okno._pokaz_ekran("bank")
    with pomost_zadan.czekaj_na(qtbot, _POL_PULPIT):
        okno.odswiez_po_zapisie()

    assert okno._ekran_podatki in okno._do_odswiezenia
    assert odczyty == []


def test_klik_wstecz_odswieza_widoczny_bank_raz_za_nowy_miesiac(okno_jdg, monkeypatch):
    """Strzałka przy widocznym ekranie czyta go raz, za nowy miesiąc. Sam oznacz-do-odczytu tego nie dowodzi."""
    okno = okno_jdg
    odczyty: list[str] = []
    odswiez_banku = EkranBank.odswiez

    def odswiez_w_banku(self) -> None:
        odczyty.append(okno._okres)
        odswiez_banku(self)

    monkeypatch.setattr(EkranBank, "odswiez", odswiez_w_banku)
    okno._zmien_okres("2026-11")
    okno._pokaz_ekran("bank")
    odczyty.clear()

    okno._naglowek.przycisk_wstecz.click()

    assert okno._okres == "2026-10"
    assert odczyty == ["2026-10"]
