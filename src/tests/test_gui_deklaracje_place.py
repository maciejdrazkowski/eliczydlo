"""Ekran „Płace — PIT-4R i PIT-11" na prawdziwym `WatekBazy`.

Odczyty i zapisy idą przez watek roboczy, więc test łapie zły podpis adaptera.
Dialogi plików i pytań są podstawiane; skutek sprawdzany jest w bazie (rejestr
złożeń) i na dysku (plik PIT-4R w katalogu programu).
"""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import deklaracje_place as modul_ekranu
from eliczydlo.gui.screens.deklaracje_place import EkranDeklaracjePlace, _AdresDialog
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki import pcc
from eliczydlo.uslugi.pozyczka_wspolnika import KIERUNKI
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot
from tests.test_place_lista import PESEL_PRACOWNIK
from tests.test_place_pit11 import _adres_pracownika, _wyplata_60000_z_zasilkiem


def _cfg(tmp_path, forma_prawna: str) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY, "forma_prawna": forma_prawna},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def forma_prawna() -> str:
    """Ekran płatnika pokazuje kartę wspólnika tylko spółce; testy JDG nadpisują tę wartość."""
    return "sp_zoo"


@pytest.fixture
def watek(qtbot, tmp_path, pomost_zadan, forma_prawna):
    cfg = _cfg(tmp_path, forma_prawna)
    sciezka_bazy = tmp_path / "test.db"
    conn = db.polacz(sciezka_bazy)
    db.migruj(conn)
    oznacz_podmiot(conn)
    conn.close()
    kolejka = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(kolejka)
    with qtbot.waitSignal(kolejka.gotowy, timeout=5000):
        kolejka.start()
    yield cfg, kolejka, sciezka_bazy
    kolejka.zatrzymaj()
    kolejka.wait()


def _czekaj(qtbot, ekran: EkranDeklaracjePlace) -> None:
    qtbot.waitUntil(lambda: not ekran._zajety, timeout=5000)


def test_okno_bez_roku_nie_wysyla_odczytu(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)

    assert ekran._zajety is False
    assert ekran._tabela_pit11.rowCount() == 0
    assert ekran._werdykt_roku.text() == modul_ekranu._UWAGA_ROK
    assert ekran._przycisk_zapisz.isEnabled()


def test_pokaz_rok_czyta_stan_i_pokazuje_brak_wyplat(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")

    ekran._pokaz_rok()
    _czekaj(qtbot, ekran)

    assert ekran._tabela_pit11.rowCount() == 0
    assert ekran._werdykt_roku.text() == "Brak osób z zatwierdzonymi wypłatami w tym roku."


def test_odnotowanie_bez_daty_zlozenia_to_uzupelnij_bez_wyslania(qtbot, watek, monkeypatch, tmp_path):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    plik = tmp_path / "PIT-4R_2026.xml"
    plik.write_bytes(b"<x/>")
    ostrzezenia: list[str] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("   ", True))
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
    )

    ekran._odnotuj_pit4r()

    assert ostrzezenia == ["Uzupełnij: kiedy złożono."]
    assert ekran._zajety is False


def test_odnotowanie_zapisuje_wpis_w_rejestrze_zlozen(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    katalog = cfg.sciezka("biezace") / "2026" / "pit4r"
    katalog.mkdir(parents=True, exist_ok=True)
    plik = katalog / "PIT-4R_2026.xml"
    plik.write_bytes(b"<x/>")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(plik), ""))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("2027-01-20 10:15", True))

    ekran._odnotuj_pit4r()
    _czekaj(qtbot, ekran)

    assert "wpis rejestru nr" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wpisy = conn.execute("SELECT rodzaj, okres, zrodlo FROM zlozenie").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wpisy] == [("PIT-4R", "2026", "recznie")]


def test_adres_pit11_bez_wymaganego_pola_nie_akceptuje(qtbot, monkeypatch):
    dialog = _AdresDialog()
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _rodzic, _tytul, tekst, *a, **k: ostrzezenia.append(tekst)
    )
    dialog._pola["PESEL"].setText("90010100009")
    dialog._pola["kod pocztowy"].setText("00-950")
    dialog._pola["kod urzędu"].setText("0202")

    dialog._zatwierdz()

    assert ostrzezenia == ["Uzupełnij: miejscowość."]
    assert not dialog.result()


def test_adres_pit11_z_polami_opcjonalnymi_pustymi_daje_none(qtbot):
    dialog = _AdresDialog()
    qtbot.addWidget(dialog)
    dialog._pola["PESEL"].setText(" 90010100009 ")
    dialog._pola["miejscowość"].setText("Warszawa")
    dialog._pola["kod pocztowy"].setText("00-950")
    dialog._pola["kod urzędu"].setText("0202")

    dane = dialog.dane()

    assert dane["pesel"] == "90010100009"
    assert dane["kod_urzedu"] == "0202"
    assert dane["wojewodztwo"] is None
    assert dane["nr_lokalu"] is None


def test_wystaw_pit11_w_oknie_zapisuje_plik_i_pokazuje_informacje_wydana(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
        _adres_pracownika(cfg, conn, kontekst_testowy())
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)

    ekran._wystaw_pit11()
    _czekaj(qtbot, ekran)

    pliki = list((cfg.sciezka("biezace") / "2026" / "pit11").glob("PIT-11_2026_*.xml"))
    assert len(pliki) == 1
    assert ekran._tabela_pit11.item(0, 4).text() == "tak"


def test_wniosek_pit11_w_oknie_zapisuje_wniosek_i_pokazuje_termin(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    conn = db.polacz(sciezka_bazy)
    try:
        _wyplata_60000_z_zasilkiem(cfg, conn, kontekst_testowy(), kod="313")
    finally:
        conn.close()
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter([(PESEL_PRACOWNIK, True), ("2027-03-03", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._wniosek_pit11()
    _czekaj(qtbot, ekran)

    assert "Informacja do 17.03.2027" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT rok, data_wniosku FROM wniosek_pit11").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(2026, "2027-03-03")]


def test_dywidenda_w_oknie_zapisuje_wplate_i_pokazuje_pit_i_termin(qtbot, watek, monkeypatch):
    # Uchwała 30.06.2027, wypłata 15.07.2027, 10 000 zł: PIT 1 900 zł, wpłata do 20.08.2027.
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setText("2026")
    odpowiedzi = iter(
        [
            ("dywidenda", True),
            ("Wspólnik Pierwszy", True),
            ("2027-06-30", True),
            ("2027-07-01", True),
            ("10000", True),
            ("2027-07-15", True),
            ("", True),
        ]
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._dywidenda()
    _czekaj(qtbot, ekran)

    tekst = ekran._werdykt_wyniku.text()
    assert "podatek 19 % 1900 zł" in tekst
    assert "wpłata do 20.08.2027" in tekst
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT pit_grosze FROM dywidenda").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [(190000,)]


def test_odsetki_wspolnika_w_oknie_zapisuja_19_procent(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter([("Wspólnik Pierwszy", True), ("5000", True), ("2027-03-10", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: next(odpowiedzi))

    ekran._odsetki_wspolnika()
    _czekaj(qtbot, ekran)

    assert "podatek 19 % 950 zł" in ekran._werdykt_wyniku.text()



def test_przyciski_wspolnika_sa_w_oknie(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)

    # Przyciski spółki i wspólnika muszą być w układzie okna, a nie tylko utworzone.
    for przycisk in (ekran._przycisk_dywidenda, ekran._przycisk_odsetki, ekran._przycisk_pozyczka):
        assert przycisk.parent() is not None
    assert not ekran._karta_wspolnika.isHidden()


@pytest.mark.parametrize("forma_prawna", ["jdg"])
def test_jdg_nie_widzi_karty_spolki_i_wspolnika(qtbot, watek):
    cfg, kolejka, _ = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)

    # JDG nie ma wspólników: karta z dywidendą i pożyczką jest ukryta, a odmowa usługi zostaje
    # dla CLI i strony.
    assert ekran._karta_wspolnika.isHidden()


def test_pozyczka_wspolnika_zapisuje_wiersz_i_pokazuje_komunikat(qtbot, watek, monkeypatch):
    cfg, kolejka, sciezka_bazy = watek
    ekran = EkranDeklaracjePlace(cfg, kolejka)
    qtbot.addWidget(ekran)
    odpowiedzi = iter(["Wspólnik Pierwszy", "2027-03-10", "20000"])
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        lambda *a, **k: (KIERUNKI[pcc.POZYCZKA_OD_WSPOLNIKA], True),
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (next(odpowiedzi), True))

    ekran._pozyczka_wspolnika()
    _czekaj(qtbot, ekran)

    assert "zwolniona z PCC" in ekran._werdykt_wyniku.text()
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT kierunek, kwota_grosze FROM pozyczka_wspolnika").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in wiersze] == [("od_wspolnika", 2000000)]
