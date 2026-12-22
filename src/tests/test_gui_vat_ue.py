"""Ekran „VAT-UE” w oknie: stan okresu z tego samego adaptera co strona."""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test okna VAT-UE wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db  # noqa: E402
from eliczydlo.core.config import Konfiguracja  # noqa: E402
from eliczydlo.gui.screens.vat_ue import (  # noqa: E402
    _POL_DOWOD,
    _POL_IMPORT,
    _POL_STAN,
    _POL_STAWKA,
    _POL_WNT,
    EkranVatUe,
)
from eliczydlo.gui.screens.vat_ue import _POL_ODLICZENIE, _POL_POZYCJE, _POL_STAN, _POL_WNT, EkranVatUe  # noqa: E402
from eliczydlo.gui.watek_bazy import WatekBazy  # noqa: E402
from tests.conftest import NIP_TESTOWY, oznacz_podmiot  # noqa: E402
from tests.test_rejestr_vat_nabycie_towarow import _faktura  # noqa: E402


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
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


def test_stan_okresu_bez_informacji_pokazuje_pusty_wynik_z_adaptera(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._okres.setText("2026-09")
    with pomost_zadan.czekaj_na(qtbot, _POL_STAN, timeout=5000):
        ekran.pokaz_stan()

    assert ekran._tabela.rowCount() == 0
    assert "nie wygenerowano jeszcze informacji" in ekran._wynik.toPlainText()


def test_wnt_z_formularza_okna_zapisuje_wiersz(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._wnt.pola
    for nazwa, tekst in (
        ("dowod", "DE-FV/2026/9"),
        ("dostawca", "Muster GmbH"),
        ("kraj", "DE"),
        ("nr_vat", "DE123456789"),
        ("data_dostawy", "2026-09-10"),
        ("data_wystawienia", "2026-09-10"),
        ("waluta", "EUR"),
        ("kwota", "1000"),
        ("kurs", "4,30"),
        ("tabela", "173/A/NBP/2026"),
    ):
        pola[nazwa].setText(tekst)
    ekran._wnt.stawka.setCurrentText("23")
    ekran._wnt.odliczenie.setCurrentIndex(1)  # pełne
    ekran._wnt.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    # 1000 EUR x 4,30 = 4300,00 zł; 23 % = 989,00 zł.
    assert "podstawa 4300.00 zł, VAT 989.00 zł" in ekran._wynik.toPlainText()
    assert "do odliczenia 989.00 zł (K_43)" in ekran._wynik.toPlainText()
    # Id nabycia z wiersza w bazie: karty Wycofaj i Usuń nabycie biorą go z tego komunikatu.
    conn = db.polacz(cfg.sciezka("baza_danych"))
    try:
        (id_nabycia,) = conn.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    assert f"Id nabycia: {id_nabycia}." in ekran._wynik.toPlainText()
    assert ekran._przycisk_wnt.isEnabled(), "zapis nie może zostawić ekranu zajętego"


def test_wnt_z_formularza_okna_pokazuje_prawo_do_odliczenia_i_zmienia_je(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._wnt.pola
    for nazwa, tekst in (
        ("dowod", "DE-FV/2026/9"),
        ("dostawca", "Muster GmbH"),
        ("kraj", "DE"),
        ("nr_vat", "DE123456789"),
        ("data_dostawy", "2026-09-10"),
        ("data_wystawienia", "2026-09-10"),
        ("waluta", "EUR"),
        ("kwota", "1000"),
        ("kurs", "4,30"),
        ("tabela", "173/A/NBP/2026"),
    ):
        pola[nazwa].setText(tekst)
    # Wybór „brak prawa” (art. 88): pozycja 4 listy, bo pierwsza to „wybierz prawo”.
    ekran._wnt.stawka.setCurrentText("23")
    ekran._wnt.odliczenie.setCurrentIndex(4)
    ekran._wnt.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_WNT, timeout=5000):
        ekran.zapisz_wnt()

    assert "bez prawa do odliczenia, K_43 pusty" in ekran._wynik.toPlainText()

    ekran._odliczenie_nabycia.pola["nabycie"].setText("1")
    ekran._odliczenie_nabycia.odliczenie.setCurrentIndex(1)  # pełne
    ekran._odliczenie_nabycia.srodek.setCurrentIndex(2)  # nie
    with pomost_zadan.czekaj_na(qtbot, _POL_ODLICZENIE, timeout=5000):
        ekran.ustaw_odliczenie()

    assert "Prawo do odliczenia zapisane." in ekran._wynik.toPlainText()
    assert ekran._przycisk_odliczenie.isEnabled(), "zapis nie może zostawić ekranu zajętego"


def test_stawka_krajowa_bez_numeru_faktury_nie_idzie_do_bazy(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran.zapisz_stawke_krajowa()

    assert "Podaj numer id faktury sprzedaży" in ekran._wynik.toPlainText()
    assert ekran._przycisk_stawka.isEnabled()


def test_wycofanie_nabycia_i_dowodu_wylaczone_w_trakcie_pracy(qtbot, watek_gotowy):
    """Drugie kliknięcie „Wycofaj” w trakcie pracy kończyłoby się odmową, która zastąpiłaby ostrzeżenie
    o korekcie. Oba przyciski wyłączają się razem z resztą ekranu i wracają po zakończeniu pracy."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._ustaw_zajety(True)
    assert not ekran._przycisk_wycofanie_nabycia.isEnabled()
    assert not ekran._przycisk_wycofanie_dowodu.isEnabled()

    ekran._ustaw_zajety(False)
    assert ekran._przycisk_wycofanie_nabycia.isEnabled()
    assert ekran._przycisk_wycofanie_dowodu.isEnabled()


def test_pozycje_wywozu_z_okna_pokazuja_id_nazwe_i_netto(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Przycisk „Pokaż pozycje faktury” idzie przez `pozycje_wywozu_ue` i pokazuje id, nazwę i netto każdej pozycji."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(
        tmp_path / "test.db", nr=1, kod="US", pozycje=(("0 EX", "1000.00"), ("0 EX", "500.00"))
    )
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._stawka_krajowa.pola["faktura"].setText(str(faktura_id))
    with pomost_zadan.czekaj_na(qtbot, _POL_POZYCJE, timeout=5000):
        ekran.pokaz_pozycje_wywozu()

    tekst = ekran._wynik.toPlainText()
    assert "| Dostawa | netto 1000.00 PLN | brak stawki" in tekst
    assert "| Dostawa | netto 500.00 PLN | brak stawki" in tekst


def _faktura_w_bazie(sciezka_bazy, *, nr: int, kod: str, pozycje) -> int:
    """Faktura sprzedaży zasilająca rejestr VAT, tak jak w produkcji. Okno pracuje na tej samej bazie."""
    conn = db.polacz(sciezka_bazy)
    try:
        oznacz_podmiot(conn)
        return _faktura(conn, nr, data="2026-09-15", kod=kod, pozycje=pozycje)
    finally:
        conn.close()


def _wiersze(sciezka_bazy, zapytanie: str) -> list[tuple[object, ...]]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute(zapytanie).fetchall()]
    finally:
        conn.close()


def test_import_z_okna_zapisuje_wiersz_nabycia(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Import towarów z okna idzie przez `zapisz_import_ue` do rejestru VAT: jeden wiersz IMP z podstawą i VAT."""
    cfg, watek = watek_gotowy
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    pola = ekran._import.pola
    for nazwa, tekst in (
        ("dowod", "23PL123456789012ABC"),
        ("dostawca", "Shenzhen Parts Ltd"),
        ("data_dopuszczenia", "2026-09-05"),
        ("kwota", "4300"),
    ):
        pola[nazwa].setText(tekst)
    ekran._import.stawka.setCurrentIndex(ekran._import.stawka.findText("23"))
    ekran._import.odliczenie.setCurrentIndex(ekran._import.odliczenie.findData("pelne"))
    ekran._import.srodek.setCurrentIndex(2)  # nie

    with pomost_zadan.czekaj_na(qtbot, _POL_IMPORT, timeout=5000):
        ekran.zapisz_import()

    # Podstawa 4300,00 zł z dokumentu celnego (K_25 i K_42); 23 % z 4300 = 989,00 zł (VAT, K_26 i K_43).
    assert "podstawa 4300.00 zł, VAT 989.00 zł" in ekran._wynik.toPlainText()
    conn_id = db.polacz(cfg.sciezka("baza_danych"))
    try:
        (id_importu,) = conn_id.execute(
            "SELECT id FROM rejestr_vat_nabycie_towarow ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn_id.close()
    assert f"Id nabycia: {id_importu}." in ekran._wynik.toPlainText()
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT rodzaj, dowod, netto_pln, podatek_pln, stawka_vat FROM rejestr_vat_nabycie_towarow",
    ) == [("IMP", "23PL123456789012ABC", "4300.00", "989.00", "23")]


def test_dowod_wywozu_z_okna_zapisuje_wiersz(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Dowód wywozu z okna idzie przez `zapisz_dowod_wdt_ue` i zostaje przy fakturze eksportu, z rodzajem EKS."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="US", pozycje=(("0 EX", "2000.00"),))
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._dowod.pola["faktura"].setText(str(faktura_id))
    ekran._dowod.pola["data_otrzymania"].setText("2026-12-01")
    ekran._dowod.pola["dokument"].setText("MRN 26PL1")
    ekran._dowod.rodzaj.setCurrentIndex(ekran._dowod.rodzaj.findText("EKS"))

    with pomost_zadan.czekaj_na(qtbot, _POL_DOWOD, timeout=5000):
        ekran.zapisz_dowod()

    assert "Dowód wywozu zapisany" in ekran._wynik.toPlainText()
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT faktura_sprzedazy_id, rodzaj, data_otrzymania, dokument FROM dowod_wdt_eksportu",
    ) == [(faktura_id, "EKS", "2026-12-01", "MRN 26PL1")]


def test_stawka_krajowa_z_okna_zapisuje_wiersz(qtbot, tmp_path, watek_gotowy, pomost_zadan):
    """Stawka krajowa z okna idzie przez `zapisz_stawke_krajowa_ue`: wiersz niesie stawkę wybraną w oknie, nie domyślną 23."""
    cfg, watek = watek_gotowy
    faktura_id = _faktura_w_bazie(tmp_path / "test.db", nr=1, kod="DE", pozycje=(("0 WDT", "1000.00"),))
    ekran = EkranVatUe(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._stawka_krajowa.pola["faktura"].setText(str(faktura_id))
    ekran._stawka_krajowa.stawka.setCurrentIndex(ekran._stawka_krajowa.stawka.findText("8"))

    with pomost_zadan.czekaj_na(qtbot, _POL_STAWKA, timeout=5000):
        ekran.zapisz_stawke_krajowa()

    assert "Stawka krajowa zapisana" in ekran._wynik.toPlainText()
    assert _wiersze(
        tmp_path / "test.db",
        "SELECT p.faktura_id, s.stawka_vat FROM stawka_krajowa_pozycji s "
        "JOIN pozycja_faktury_sprzedazy p ON p.id = s.pozycja_faktury_id",
    ) == [(faktura_id, "8")]
