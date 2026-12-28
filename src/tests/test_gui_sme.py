"""Ekran „Podatki i deklaracje > Zwolnienie SME” w oknie (art. 113b ustawy o VAT).

Okno zapisuje i czyta przez te same funkcje co strona i CLI (`polecenia.zapisz_zwolnienie_sme`,
`zapisz_kurs_euro_sme`, `pobierz_stan_sme`, `wydruk_informacji_sme`). Dowody to wiersz w bazie,
plik w katalogu eksportu i treść etykiet z usługi; formularz nie wysyła pustego pola.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

from PySide6.QtWidgets import QDialog, QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens import sme as ekran_sme
from eliczydlo.gui.screens.korespondencja_urzedu import EkranKorespondencjiUrzedu
from eliczydlo.gui.screens.sme import EkranSme, _FormularzDialog, _POLA_ZWOLNIENIA
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

NUMER_EX = "PL123456EX"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2020, 1, 1), "status_vat": "niezarejestrowany"},
            "podatki": {"kod_urzedu_skarbowego": "2213"},
            "jpk": {"kwota_przychodu_2024": "1000"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
        },
    )


@pytest.fixture
def watek_jdg(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"
    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup, nip=NIP_TESTOWY, nazwa="Testowa")
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zasiej_zwolnienie(cfg, sciezka_bazy) -> None:
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.zapisz_zwolnienie_sme(
            cfg,
            conn,
            numer_ex=NUMER_EX,
            panstwa_tekst="DE",
            od_tekst="2026-01-01",
            kontekst=kontekst_testowy("zasiew okna SME", nip=NIP_TESTOWY),
        )
    finally:
        conn.close()


def _zwolnienia(sciezka_bazy) -> list[tuple]:
    """Wiersz zwolnienia jako (numer EX, aktywne państwa po przecinku, początek numeru).

    Schemat po migracji 0367: państwa są w `zwolnienie_sme_panstwo`, a numer w `zwolnienie_sme`."""
    conn = db.polacz(sciezka_bazy)
    try:
        panstwa = ",".join(
            w[0]
            for w in conn.execute(
                "SELECT panstwo FROM zwolnienie_sme_panstwo WHERE do IS NULL ORDER BY panstwo"
            ).fetchall()
        )
        wiersze = conn.execute("SELECT numer_ex, numer_od FROM zwolnienie_sme").fetchall()
        return [(numer_ex, panstwa, od) for numer_ex, od in wiersze]
    finally:
        conn.close()


def _zlozenia(sciezka_bazy) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute("SELECT rok, kwartal, data_zlozenia FROM sme_informacja_zlozona").fetchall()
        return [tuple(w) for w in wiersze]
    finally:
        conn.close()


def _kursy_euro(sciezka_bazy) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute("SELECT rok, kurs, dzien_kursu FROM kurs_euro_sme").fetchall()]
    finally:
        conn.close()


def _wpisz_kurs_z_ekranu(ekran, monkeypatch, odpowiedz_pytania) -> None:
    """Kurs 4,2500 z dnia 2.01.2026 w dialogu; pytanie o potwierdzenie dostaje zadaną odpowiedź."""
    ekran._rok.setValue(2026)
    monkeypatch.setattr(_FormularzDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        _FormularzDialog,
        "wartosci",
        lambda self: {"dzien_kursu_tekst": "2026-01-02", "kurs_tekst": "4,2500", "zrodlo": "kurs EBC EUR/PLN z 2.01.2026"},
    )
    monkeypatch.setattr(ekran_sme.QMessageBox, "question", lambda *_a, **_k: odpowiedz_pytania)
    monkeypatch.setattr(ekran_sme.QMessageBox, "information", lambda *_a, **_k: None)
    ekran._wpisz_kurs()


def test_kurs_euro_bez_potwierdzenia_nie_zapisuje(qtbot, watek_jdg, monkeypatch):
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    _wpisz_kurs_z_ekranu(ekran, monkeypatch, QMessageBox.StandardButton.No)
    qtbot.wait(300)

    assert _kursy_euro(sciezka_bazy) == []


def test_kurs_euro_po_potwierdzeniu_zapisuje_wiersz(qtbot, watek_jdg, monkeypatch):
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    _wpisz_kurs_z_ekranu(ekran, monkeypatch, QMessageBox.StandardButton.Yes)
    qtbot.waitUntil(lambda: _kursy_euro(sciezka_bazy) != [], timeout=5000)

    assert _kursy_euro(sciezka_bazy) == [(2026, "4.2500", "2026-01-02")]


def test_okno_odswieza_zwolnienie_sme_przy_wejsciu_i_po_odswiezeniu_danych(qtbot, watek_jdg, monkeypatch):
    """Obrót SME nie może zostać z chwili budowy okna: przy wejściu na ekran i w `_odswiez_dane` (po zapisie w innym
    ekranie i po kopii z serwera) ekran SME i korespondencji czyta dane od nowa. Liczba wywołań: wejście 1, odswiez 2."""
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    okno = OknoGlowne(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(okno)
    wywolania: list[str] = []
    monkeypatch.setattr(EkranSme, "odswiez", lambda self: wywolania.append("sme"))
    monkeypatch.setattr(EkranKorespondencjiUrzedu, "odswiez", lambda self: wywolania.append("korespondencja"))

    okno._przelacz_ekran_nawigacji(okno._numer_ekranu["sme"])
    assert wywolania == ["sme"]

    okno._odswiez_dane()
    assert wywolania == ["sme", "sme", "korespondencja"]


# --- adaptery wprost (ta sama droga co okno) ---


def test_adapter_zapisuje_zwolnienie_i_kurs_jak_strona_i_cli(watek_jdg):
    cfg, _watek, sciezka_bazy = watek_jdg
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.zapisz_zwolnienie_sme(
            cfg,
            conn,
            numer_ex=NUMER_EX,
            panstwa_tekst="DE,CZ",
            od_tekst="2026-01-01",
            kontekst=kontekst_testowy("adapter SME", nip=NIP_TESTOWY),
        )
        polecenia.zapisz_kurs_euro_sme(
            cfg,
            conn,
            rok=2026,
            dzien_kursu_tekst="2026-01-01",
            kurs_tekst="4,2500",
            zrodlo="kurs EBC EUR/PLN z 1.01.2026",
            kontekst=kontekst_testowy("adapter SME", nip=NIP_TESTOWY),
        )
    finally:
        conn.close()

    assert _zwolnienia(sciezka_bazy) == [(NUMER_EX, "CZ,DE", "2026-01-01")]
    conn = db.polacz(sciezka_bazy)
    try:
        kurs = conn.execute("SELECT kurs, dzien_kursu FROM kurs_euro_sme WHERE rok = 2026").fetchall()
    finally:
        conn.close()
    assert [tuple(w) for w in kurs] == [("4.2500", "2026-01-01")]


# --- formularze ---


def test_formularz_zwolnienia_nie_ma_wartosci_startowych(qtbot):
    dialog = _FormularzDialog("Numer EX i państwa SME", _POLA_ZWOLNIENIA)
    qtbot.addWidget(dialog)
    assert dialog.wartosci() == {"numer_ex": "", "panstwa_tekst": "", "od_tekst": ""}


def test_pusty_formularz_zwolnienia_nie_przechodzi_walidacji(qtbot, monkeypatch):
    dialog = _FormularzDialog("Numer EX i państwa SME", _POLA_ZWOLNIENIA)
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(ekran_sme.QMessageBox, "warning", lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc))
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and ostrzezenia[0].startswith("Uzupełnij: ")
    assert "numer EX" in ostrzezenia[0]


# --- ekran ---


def test_ekran_pokazuje_numer_ex_i_limit_z_uslugi(qtbot, watek_jdg):
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    assert "Państwa: DE" in ekran._etykieta_profil.text()
    assert "Brak kursu euro EBC" in ekran._etykieta_kurs.text()
    assert "Limit obrotu UE: 100000,00 euro" in ekran._etykieta_obrot.text()


def test_ekran_pokazuje_dzien_dezaktywacji_numeru_ex_po_rezygnacji(qtbot, watek_jdg):
    """Rezygnacja z jedynego państwa zgłoszona 15.02.2026: skuteczna od 1.04.2026, więc zwolnienie w DE trwa do
    31.03.2026 włącznie i numer EX jest dezaktywowany tym dniem. Profil pokazuje to jak CLI."""
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.rezygnuj_zwolnienie_sme(
            cfg,
            conn,
            panstwa_tekst="DE",
            zlozono_tekst="2026-02-15",
            kontekst=kontekst_testowy("rezygnacja okna SME", nip=NIP_TESTOWY),
        )
    finally:
        conn.close()
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    profil = ekran._etykieta_profil.text()

    assert "Państwo DE po rezygnacji: zwolnienie do 31.03.2026 włącznie." in profil
    assert "Numer EX dezaktywowany: ostatni dzień ważności 31.03.2026." in profil


def test_zapis_numeru_ex_z_ekranu_zapisuje_wiersz(qtbot, watek_jdg, monkeypatch):
    cfg, watek, sciezka_bazy = watek_jdg
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: ekran._etykieta_profil.text() != "", timeout=5000)

    monkeypatch.setattr(_FormularzDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        _FormularzDialog,
        "wartosci",
        lambda self: {"numer_ex": NUMER_EX, "panstwa_tekst": "DE", "od_tekst": "2026-01-01"},
    )
    monkeypatch.setattr(ekran_sme.QMessageBox, "information", lambda *_: None)
    ekran._wpisz_zwolnienie()
    qtbot.waitUntil(lambda: _zwolnienia(sciezka_bazy) != [], timeout=5000)

    assert _zwolnienia(sciezka_bazy) == [(NUMER_EX, "DE", "2026-01-01")]


def test_informacja_kwartalna_zapisuje_plik_i_pokazuje_sciezke(qtbot, watek_jdg, monkeypatch):
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    ekran._rok.setValue(2026)
    ekran._kwartal.setCurrentIndex(0)  # I kwartał
    ekran._zapisz_informacje()
    qtbot.waitUntil(lambda: "Zapisano w pliku" in ekran._etykieta_plik.text(), timeout=5000)

    plik = cfg.sciezka("eksport") / "sme-informacja-2026-kw1.txt"
    assert plik.is_file()
    assert f"Numer identyfikacyjny EX: {NUMER_EX}" in plik.read_text(encoding="utf-8")
    assert str(plik) in ekran._etykieta_plik.text()


def test_zlozenie_informacji_z_ekranu_zapisuje_wiersz(qtbot, watek_jdg, monkeypatch):
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    ekran._rok.setValue(2026)
    ekran._kwartal.setCurrentIndex(0)  # I kwartał
    monkeypatch.setattr(_FormularzDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(_FormularzDialog, "wartosci", lambda self: {"data_tekst": "2026-05-04"})
    monkeypatch.setattr(ekran_sme.QMessageBox, "information", lambda *_: None)
    ekran._odnotuj_zlozenie()
    qtbot.waitUntil(lambda: _zlozenia(sciezka_bazy) != [], timeout=5000)

    assert _zlozenia(sciezka_bazy) == [(2026, 1, "2026-05-04")]


def test_rezygnacja_z_ekranu_zapisuje_koniec_zwolnienia_jak_cli(qtbot, watek_jdg, monkeypatch):
    """Rezygnacja z DE zgłoszona 15.02.2026 idzie przez `rezygnuj_zwolnienie_sme`, tę samą usługę co CLI. Profil
    pokazuje koniec w DE i dezaktywację numeru EX tak samo jak po rezygnacji z CLI (31.03.2026 włącznie)."""
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    monkeypatch.setattr(_FormularzDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        _FormularzDialog,
        "wartosci",
        lambda self: {"panstwa_tekst": "DE", "zlozono_tekst": "2026-02-15"},
    )
    monkeypatch.setattr(ekran_sme.QMessageBox, "information", lambda *_a, **_k: None)
    ekran._rezygnuj()
    qtbot.waitUntil(lambda: "Państwo DE po rezygnacji" in ekran._etykieta_profil.text(), timeout=5000)

    profil = ekran._etykieta_profil.text()
    assert "Państwo DE po rezygnacji: zwolnienie do 31.03.2026 włącznie." in profil
    assert "Numer EX dezaktywowany: ostatni dzień ważności 31.03.2026." in profil


def test_korekta_kursu_waluty_z_ekranu_zapisuje_dziennik(qtbot, watek_jdg, monkeypatch):
    """Kurs SEK wpisany jako 112,3450 (zamiast 11,3450): korekta w oknie na 11,2345 z powodem zostawia
    `kurs_ebc_waluty_skorygowany` w dzienniku. Bez przycisku okno nie miało tej ścieżki."""
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.zapisz_kurs_waluty_sme(
            cfg,
            conn,
            rok=2026,
            waluta="SEK",
            dzien_kursu_tekst="2026-01-02",
            kurs_tekst="112,3450",
            zrodlo="kurs EBC SEK z 2.01.2026",
            kontekst=kontekst_testowy("zasiew kursu waluty SME", nip=NIP_TESTOWY),
        )
    finally:
        conn.close()
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    ekran._rok.setValue(2026)
    monkeypatch.setattr(_FormularzDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        _FormularzDialog,
        "wartosci",
        lambda self: {
            "waluta": "SEK",
            "dzien_kursu_tekst": "2026-01-02",
            "kurs_tekst": "11,2345",
            "zrodlo": "kurs EBC SEK z 2.01.2026",
            "powod": "literówka w kursie",
        },
    )
    monkeypatch.setattr(ekran_sme.QMessageBox, "information", lambda *_a, **_k: None)
    monkeypatch.setattr(ekran_sme.QMessageBox, "warning", lambda *_a, **_k: None)
    ekran._popraw_kurs_waluty()
    qtbot.waitUntil(lambda: _dziennik(sciezka_bazy, "kurs_ebc_waluty_skorygowany") == 1, timeout=5000)


def _dziennik(sciezka_bazy, operacja: str) -> int:
    conn = db.polacz(sciezka_bazy)
    try:
        return conn.execute("SELECT count(*) FROM dziennik_zdarzen WHERE operacja = ?", (operacja,)).fetchone()[0]
    finally:
        conn.close()


def test_korekta_kursu_euro_z_ekranu_poprawia_wiersz_i_zapisuje_dziennik(qtbot, watek_jdg, monkeypatch):
    """Kurs wpisany jako 42,5000, korekta w oknie na 4,2500 z powodem: wiersz ma nowy kurs, dziennik stary i nowy."""
    cfg, watek, sciezka_bazy = watek_jdg
    _zasiej_zwolnienie(cfg, sciezka_bazy)
    conn = db.polacz(sciezka_bazy)
    try:
        polecenia.zapisz_kurs_euro_sme(
            cfg,
            conn,
            rok=2026,
            dzien_kursu_tekst="2026-01-02",
            kurs_tekst="42,5000",
            zrodlo="kurs EBC EUR/PLN z 2.01.2026",
            kontekst=kontekst_testowy("zasiew kursu SME", nip=NIP_TESTOWY),
        )
    finally:
        conn.close()
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    qtbot.waitUntil(lambda: NUMER_EX in ekran._etykieta_profil.text(), timeout=5000)

    ekran._rok.setValue(2026)
    monkeypatch.setattr(_FormularzDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        _FormularzDialog,
        "wartosci",
        lambda self: {
            "dzien_kursu_tekst": "2026-01-02",
            "kurs_tekst": "4,2500",
            "zrodlo": "kurs EBC EUR/PLN z 2.01.2026",
            "powod": "literówka w kursie",
        },
    )
    monkeypatch.setattr(ekran_sme.QMessageBox, "information", lambda *_a, **_k: None)
    ekran._popraw_kurs()
    qtbot.waitUntil(lambda: _kursy_euro(sciezka_bazy) == [(2026, "4.2500", "2026-01-02")], timeout=5000)

    conn = db.polacz(sciezka_bazy)
    try:
        liczba = conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'kurs_euro_sme_skorygowany'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert liczba == 1


def test_ustaw_okres_przestawia_rok_sme_bez_odczytu(qtbot, watek_jdg, monkeypatch):
    """Rok SME idzie za miesiącem nagłówka. Sama zmiana nie zleca odczytu: zrobi to okno przy wejściu."""
    cfg, watek, _sciezka_bazy = watek_jdg
    ekran = EkranSme(cfg, watek)
    qtbot.addWidget(ekran)
    wywolania: list[int] = []
    monkeypatch.setattr(ekran, "odswiez", lambda: wywolania.append(1))

    ekran.ustaw_okres("2027-01")

    assert ekran._rok.value() == 2027
    assert wywolania == []
