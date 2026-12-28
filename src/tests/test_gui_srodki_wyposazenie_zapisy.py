"""Okno „Ewidencja wyposażenia” z ekranu Środki trwałe: zapis i odczyt przez `WatekBazy`.

Dowód to wiersz w `wyposazenie` i wpis `wyposazenie_dodane` w `dziennik_zdarzen`. Odmowa usługi
(brak pola, data przyjęcia przed datą nabycia) nie zostawia ani wiersza, ani wpisu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QDialog

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_srodki_trwale as dialogi_modul
from eliczydlo.gui.formularz_zapisu import FormularzZapisu
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

ROK = 2026


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def przygotuj(qtbot, tmp_path, pomost_zadan):
    """Fabryka: świeża baza z właścicielem i uruchomiony wątek bazy."""
    watki: list[WatekBazy] = []

    def przygotuj_watek() -> tuple[Konfiguracja, WatekBazy, Path]:
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn)
        conn.close()
        watek = WatekBazy(cfg, sciezka_bazy)
        pomost_zadan.sledz(watek)
        with qtbot.waitSignal(watek.gotowy, timeout=5000):
            watek.start()
        watki.append(watek)
        return cfg, watek, sciezka_bazy

    yield przygotuj_watek
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def _zapytanie(sciezka_bazy: Path, sql: str, parametry: tuple = ()) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(wiersz) for wiersz in conn.execute(sql, parametry).fetchall()]
    finally:
        conn.close()


def _formularz_zaakceptowany(monkeypatch, wartosci: dict[str, str]) -> None:
    monkeypatch.setattr(FormularzZapisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FormularzZapisu, "wartosci", lambda self: dict(wartosci))


def _przechwyc_komunikaty(monkeypatch) -> list[str]:
    komunikaty: list[str] = []
    monkeypatch.setattr(
        dialogi_modul.QMessageBox,
        "information",
        lambda _rodzic, _tytul, tresc: komunikaty.append(tresc),
    )
    return komunikaty


def _przechwyc_odmowy(monkeypatch) -> list[str]:
    odmowy: list[str] = []
    monkeypatch.setattr(
        dialogi_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek))
    )
    return odmowy


_WARTOSCI_WYPOSAZENIA = {
    "data_nabycia": "2026-03-02",
    "data_przyjecia": "2026-03-05",
    "numer_dowodu_zakupu": "FV 12/03/2026",
    "nazwa": "Monitor 27 cali",
    "cena_nabycia": "1200,00",
    "uwagi": "",
}


def test_formularz_wyposazenia_nie_podstawia_wartosci(qtbot):
    dialog = FormularzZapisu("Dodaj pozycję", dialogi_modul._POLA_WYPOSAZENIA)
    qtbot.addWidget(dialog)
    assert set(dialog.wartosci().values()) == {""}


def test_formularz_wyposazenia_zatrzymuje_sie_na_pustym_polu_wymaganym(qtbot, monkeypatch):
    dialog = FormularzZapisu("Dodaj pozycję", dialogi_modul._POLA_WYPOSAZENIA)
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        dialogi_modul.QMessageBox, "warning", lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc)
    )
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and "Numer dowodu zakupu" in ostrzezenia[0]
    # Uwagi są opcjonalne, więc brak nie blokuje formularza.
    assert "Uwagi" not in ostrzezenia[0]


def test_dodanie_wyposazenia_zapisuje_wiersz_i_wpis_dziennika(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    _formularz_zaakceptowany(monkeypatch, _WARTOSCI_WYPOSAZENIA)
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._dodaj()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty[0].startswith("Dodano pozycję nr 1: Monitor 27 cali")
    wiersze = _zapytanie(
        sciezka_bazy,
        "SELECT lp, data_nabycia, data_przyjecia, numer_dowodu_zakupu, nazwa, cena_nabycia, uwagi "
        "FROM wyposazenie",
    )
    assert wiersze == [
        (1, "2026-03-02", "2026-03-05", "FV 12/03/2026", "Monitor 27 cali", "1200.00", None)
    ]
    assert _zapytanie(
        sciezka_bazy, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wyposazenie_dodane'"
    ) == [(1,)]
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    assert dialog._tabela.item(0, 1).text() == "Monitor 27 cali"
    assert dialog._tabela.item(0, 6).text() == "1200.00"


def test_przyjecie_przed_nabyciem_jest_odmowa_bez_wiersza_i_wpisu(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    _formularz_zaakceptowany(
        monkeypatch, {**_WARTOSCI_WYPOSAZENIA, "data_nabycia": "2026-03-05", "data_przyjecia": "2026-03-02"}
    )
    odmowy = _przechwyc_odmowy(monkeypatch)
    dialog._dodaj()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "wcześniejsza niż data nabycia" in odmowy[0]
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM wyposazenie") == [(0,)]
    assert _zapytanie(
        sciezka_bazy, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'wyposazenie_dodane'"
    ) == [(0,)]


def test_wyposazenie_otwarte_ponownie_nie_rzuca_przy_rejestracji(qtbot, przygotuj):
    cfg, watek, _ = przygotuj()
    pierwsze = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(pierwsze)
    # Zamknięcie wyrejestrowuje id; bez tego drugie otwarcie na tym samym wątku rzuciłoby ValueError.
    pierwsze.reject()
    drugie = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(drugie)
    qtbot.waitUntil(lambda: drugie._tabela.rowCount() == 0, timeout=5000)
    drugie.reject()


def test_zla_cena_jest_odmowa_bez_zapisu(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    _formularz_zaakceptowany(monkeypatch, {**_WARTOSCI_WYPOSAZENIA, "cena_nabycia": "1200,001"})
    odmowy = _przechwyc_odmowy(monkeypatch)
    dialog._dodaj()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "więcej niż dwa miejsca po przecinku" in odmowy[0]
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM wyposazenie") == [(0,)]


def _pozycja_w_oknie(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)
    _formularz_zaakceptowany(monkeypatch, _WARTOSCI_WYPOSAZENIA)
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._dodaj()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    dialog._tabela.setCurrentCell(0, 0)
    return dialog, sciezka_bazy


def test_likwidacja_zapisuje_date_i_pokazuje_zlikwidowano(qtbot, przygotuj, monkeypatch):
    """Przycisk „Zlikwiduj…” na zaznaczonej pozycji zapisuje datę i przyczynę przez `zlikwiduj_wyposazenie`
    i pokazuje komunikat „Zlikwidowano”. Dowodem jest wiersz z datą likwidacji, a wiersz zostaje.

    Stary kod nie ma przycisku ani metody `_zlikwiduj`, a jego `_wynik_gotowy` pokazywałby dla takiego wyniku
    „Dodano pozycję”. Oczekiwane: komunikat „Zlikwidowano pozycję nr 1” i jeden wiersz z 30.06.2026.
    """
    dialog, sciezka_bazy = _pozycja_w_oknie(qtbot, przygotuj, monkeypatch)

    _formularz_zaakceptowany(monkeypatch, {"data_likwidacji": "2026-06-30", "przyczyna": "zużycie"})
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._zlikwiduj()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty[0].startswith("Zlikwidowano pozycję nr 1: Monitor 27 cali od 2026-06-30")
    assert _zapytanie(
        sciezka_bazy, "SELECT data_likwidacji, przyczyna_likwidacji FROM wyposazenie"
    ) == [("2026-06-30", "zużycie")]


def test_zlikwidowana_pozycja_ma_date_w_tabeli_i_zablokowany_przycisk(qtbot, przygotuj, monkeypatch):
    """Po likwidacji wiersz w oknie pokazuje datę i przyczynę w kolumnie „Likwidacja”, a przycisk „Zlikwiduj…”
    dla tej zaznaczonej pozycji jest wyłączony, żeby nie dostawać odmowy dopiero po wypełnieniu formularza.

    Stary kod nie ma kolumny likwidacji, a przycisk zostaje aktywny dla zlikwidowanej pozycji. Oczekiwane: w kolumnie 5
    tekst „2026-06-30, zużycie”, a `_przycisk_zlikwiduj` wyłączony po zaznaczeniu tego wiersza.
    """
    dialog, _sciezka_bazy = _pozycja_w_oknie(qtbot, przygotuj, monkeypatch)
    _formularz_zaakceptowany(monkeypatch, {"data_likwidacji": "2026-06-30", "przyczyna": "zużycie"})
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._zlikwiduj()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)

    dialog.odswiez()
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)
    dialog._tabela.setCurrentCell(0, 0)

    assert dialog._tabela.item(0, 5).text() == "2026-06-30, zużycie"
    assert dialog._przycisk_zlikwiduj.isEnabled() is False


def test_likwidacja_przed_przyjeciem_jest_odmowa_bez_zmiany_wiersza(qtbot, przygotuj, monkeypatch):
    """Data likwidacji wcześniejsza niż przyjęcie (5.03.2026) to odmowa usługi z komunikatem na oknie i bez zapisu.

    Stary kod nie ma `_zlikwiduj`, więc test pada na braku metody. Oczekiwane: odmowa „wcześniejsza niż data przyjęcia”
    i kolumna `data_likwidacji` pusta.
    """
    dialog, sciezka_bazy = _pozycja_w_oknie(qtbot, przygotuj, monkeypatch)

    _formularz_zaakceptowany(monkeypatch, {"data_likwidacji": "2026-03-01", "przyczyna": "zużycie"})
    odmowy = _przechwyc_odmowy(monkeypatch)
    dialog._zlikwiduj()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "wcześniejsza niż data przyjęcia" in odmowy[0]
    assert _zapytanie(sciezka_bazy, "SELECT data_likwidacji FROM wyposazenie") == [(None,)]
