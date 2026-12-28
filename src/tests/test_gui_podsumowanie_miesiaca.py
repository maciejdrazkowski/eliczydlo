"""Ekran „Rozliczenie miesiąca — Podsumowanie" (PySide6, przez prawdziwy
wątek roboczy).

Dowód od strony ODBIORCY: właściciel wpisuje okres i klika „Pokaż”, a
okno pokazuje DOKŁADNIE ten tekst, który zwraca adapter
(`pobierz_podsumowanie`), z banerem „WSTĘPNE” dla miesiąca otwartego.
Błąd odczytu zdejmuje wynik sprzed błędu — tekst z zaległego zlecenia
nie jest „aktualnym wynikiem”.
"""

from __future__ import annotations

from datetime import date

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QMessageBox

from eliczydlo.bledy import KonfiguracjaError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.podsumowanie_miesiaca import (
    _POL_DANE,
    _POL_EMAIL,
    EkranPodsumowanieMiesiaca,
    PodsumowanieMailaDialog,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import podsumowanie as uslugi_podsumowanie
from tests.conftest import (
    NIP_TESTOWY,
    kontekst_testowy,
    oznacz_podmiot,
    zasiej_zbieg_tytulow,
)
from tests.test_podsumowanie_miesiaca import _wpis
from tests.web.pomocnicze_miesiaca import (
    PRODUKCJA_ZDANIE,
    podmien_platnosci,
    pozycje_z_produkcji,
)

ROK = 2026
OKRES = "2026-07"


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": "1990-01-01",
                "email": "test@example.com",
            },
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 7, 14), "status_vat": "czynny"},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db", "biezace": "biezace"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


def _uruchom_watek(qtbot, pomost_zadan, tmp_path):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    oznacz_podmiot(conn_setup)
    _wpis(conn_setup, okres=OKRES, przychod="1000.00")
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


def test_okno_pokazuje_ten_sam_tekst_co_adapter_z_banerem_wstepne(
    qtbot, tmp_path, pomost_zadan
):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran._pokaz()
        assert ekran._dane is not None

        # Miesiąc lipiec nie jest zamknięty — baner mówi WSTĘPNE, a przyciski
        # PDF i e-mail stają się dostępne dopiero z danymi.
        assert "WSTĘPNE" in ekran._baner.text()
        assert ekran._przycisk_pdf.isEnabled() is True
        assert ekran._przycisk_email.isEnabled() is True

        conn = db.polacz(sciezka_bazy)
        try:
            dane = polecenia.pobierz_podsumowanie(
                cfg, conn, OKRES, kontekst=kontekst_testowy("test GUI podsumowania")
            )
        finally:
            conn.close()
        assert ekran._tekst.toPlainText() == dane.tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_odczytu_zdejmuje_wynik_sprzed_bledu(qtbot, tmp_path, pomost_zadan):
    """Wołane wprost (wzorem `test_gui_platnosci_miesiaca`): po błędzie
    odczytu ekran NIE MA prawa zostawić tekstu poprzedniego okresu."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran._pokaz()
        assert ekran._dane is not None

        ekran._blad(_POL_DANE, KonfiguracjaError("awaria odczytu"))

        assert ekran._dane is None
        assert ekran._tekst.toPlainText() == ""
        assert ekran._przycisk_pdf.isEnabled() is False
        assert ekran._przycisk_email.isEnabled() is False
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_okno_pokazuje_wiersz_sum_z_produkcji(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Okno bierze wiersz sum z tej samej usługi co CLI i strona: przypadek z
    produkcji (`pozycje_z_produkcji`) ma w tekście okna te same trzy liczby."""
    podmien_platnosci(monkeypatch, pozycje_z_produkcji())
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran._pokaz()

        assert ekran._dane is not None
        assert PRODUKCJA_ZDANIE in ekran._tekst.toPlainText()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ustaw_okres_wpisuje_miesiac_bez_odczytu_a_odswiez_czyta(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Miesiąc z nagłówka wchodzi do pola i nic nie czyta; odczyt zleca dopiero `odswiez`."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        odczyty: list[tuple[object, ...]] = []
        wyslij_oryginalny = ekran._kontekst.wyslij

        def licznik(*a, **k):
            odczyty.append(a)
            return wyslij_oryginalny(*a, **k)

        monkeypatch.setattr(ekran._kontekst, "wyslij", licznik)

        ekran.ustaw_okres(OKRES)

        assert ekran._pole_okres.text() == OKRES
        assert odczyty == []

        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran.odswiez()
        assert len(odczyty) == 1
        assert ekran._dane is not None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pierwsze_wejscie_czyta_podsumowanie_z_pola_okresu(qtbot, tmp_path, pomost_zadan):
    """Pierwsze pokazanie ekranu: miesiąc z nagłówka jest w polu, danych jeszcze nie ma. Odczyt idzie bez klikania
    „Pokaż”. Przycisk PDF jest wyłączony, dopóki nie ma danych, więc zajętość sprawdza się przez „Pokaż”."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran.ustaw_okres(OKRES)
        assert ekran._przycisk_pdf.isEnabled() is False
        assert ekran._przycisk_pokaz.isEnabled() is True

        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran.odswiez()
        assert ekran._dane is not None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_po_bledzie_odczytu_ponowne_wejscie_czyta_ponownie(qtbot, tmp_path, pomost_zadan):
    """Błąd pierwszego odczytu nie blokuje ekranu: ponowne odświeżenie z tym samym miesiącem w polu znów czyta,
    a przycisk „Pokaż” wraca do aktywnego."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran.ustaw_okres(OKRES)
        ekran._blad(_POL_DANE, KonfiguracjaError("awaria odczytu"))
        assert ekran._przycisk_pokaz.isEnabled() is True

        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran.odswiez()
        assert ekran._dane is not None
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dialog_odbiorcow_nie_wysyla_bez_adresata(qtbot):
    dialog = PodsumowanieMailaDialog(OKRES)
    qtbot.addWidget(dialog)
    wyslij = dialog._przyciski.button(QDialogButtonBox.StandardButton.Ok)
    assert wyslij.isEnabled() is False

    dialog._pole_odbiorcy.setText("wlasciciel@example.test, ksiegowa@example.test")

    assert wyslij.isEnabled() is True
    assert dialog.odbiorcy() == ("wlasciciel@example.test", "ksiegowa@example.test")


def test_anulowanie_dialogu_wysylki_nie_zleca_listu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Anulowanie dialogu odbiorców: list nie wychodzi i przyciski nie przechodzą w stan „Pracuję…”."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran._pokaz()

        monkeypatch.setattr(PodsumowanieMailaDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
        zlecenia: list[object] = []
        monkeypatch.setattr(polecenia, "wyslij_podsumowanie_email", lambda *a, **k: zlecenia.append((a, k)))

        ekran._przycisk_email.click()

        assert zlecenia == []
        assert ekran._przycisk_email.isEnabled() is True
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_akceptacja_dialogu_przekazuje_okres_odbiorcow_i_dopisek(qtbot, tmp_path, pomost_zadan, monkeypatch):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranPodsumowanieMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText(OKRES)
        with pomost_zadan.czekaj_na(qtbot, _POL_DANE):
            ekran._pokaz()

        monkeypatch.setattr(PodsumowanieMailaDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(PodsumowanieMailaDialog, "odbiorcy", lambda self: ("ksiegowa@example.test",))
        monkeypatch.setattr(PodsumowanieMailaDialog, "dopisek", lambda self: "Proszę o przegląd")
        wyslane: list[tuple[object, ...]] = []

        def atrapa(cfg_, conn_, okres, odbiorcy, *, kontekst, tresc=None):
            wyslane.append((okres, odbiorcy, tresc))
            return None

        monkeypatch.setattr(polecenia, "wyslij_podsumowanie_email", atrapa)
        monkeypatch.setattr(uslugi_podsumowanie, "opis_wysylki", lambda wynik: "wysłano")
        komunikaty: list[tuple[object, ...]] = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda *a, **k: komunikaty.append(a) or QMessageBox.StandardButton.Ok,
        )

        with pomost_zadan.czekaj_na(qtbot, _POL_EMAIL):
            ekran._przycisk_email.click()

        assert wyslane == [(OKRES, ("ksiegowa@example.test",), "Proszę o przegląd")]
        assert len(komunikaty) == 1
    finally:
        watek.zatrzymaj()
        watek.wait()
