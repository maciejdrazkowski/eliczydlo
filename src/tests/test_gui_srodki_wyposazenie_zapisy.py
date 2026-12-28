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
    assert dialog._tabela.item(0, 5).text() == "1200.00"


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


def _formularz_likwidacji_zaakceptowany(monkeypatch, wartosci: dict[str, str]) -> None:
    monkeypatch.setattr(FormularzZapisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FormularzZapisu, "wartosci", lambda self: dict(wartosci))


def test_likwidacja_z_okna_zapisuje_date_i_przyczyne(qtbot, przygotuj, monkeypatch):
    """Przycisk „Zlikwiduj…” w oknie zapisuje datę i przyczynę na pozycji, tak jak usługa.
    Ręcznie: pozycja nr 1 dodana z okna (przyjęcie 2026-03-05), likwidacja 2026-06-30, przyczyna „zużycie”.
    Oczekiwane: w bazie `data_likwidacji` 2026-06-30 i przyczyna „zużycie”, komunikat „Zlikwidowano…”.
    Na kodzie sprzed poprawki okna przycisku nie ma, więc `_zlikwiduj` pada na AttributeError."""
    cfg, watek, sciezka_bazy = przygotuj()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    _formularz_zaakceptowany(monkeypatch, _WARTOSCI_WYPOSAZENIA)
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    dialog._dodaj()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)

    _formularz_likwidacji_zaakceptowany(
        monkeypatch, {"id_pozycji": "1", "data_likwidacji": "2026-06-30", "przyczyna": "zużycie"}
    )
    komunikaty.clear()
    dialog._zlikwiduj()
    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)

    assert komunikaty[0] == "Zlikwidowano pozycję wyposażenia."
    assert _zapytanie(sciezka_bazy, "SELECT data_likwidacji, przyczyna_likwidacji FROM wyposazenie") == [
        ("2026-06-30", "zużycie"),
    ]


def test_likwidacja_po_odmowie_pozostaje_dostepna_i_nie_rzuca_przy_ponownym_otwarciu(qtbot, przygotuj, monkeypatch):
    """Po odmowie likwidacji przycisk działa dalej, a ponowne otwarcie okna nie rzuca `ValueError`
    z rejestru błędów (wyrejestrowanie na `finished`).
    Ręcznie: likwidacja z pustą przyczyną to odmowa, potem okno zamknięte i otwarte ponownie.
    Oczekiwane: odmowa w `odmowy`, przycisk znów aktywny, drugie okno buduje się bez błędu.
    Na kodzie sprzed poprawki `_zlikwiduj` nie istnieje, więc test pada na AttributeError."""
    cfg, watek, _ = przygotuj()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 0, timeout=5000)

    odmowy = _przechwyc_odmowy(monkeypatch)
    _formularz_likwidacji_zaakceptowany(
        monkeypatch, {"id_pozycji": "1", "data_likwidacji": "2026-06-30", "przyczyna": "   "}
    )
    dialog._zlikwiduj()
    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "przyczyna_likwidacji" in odmowy[0]
    assert dialog._przycisk_zlikwiduj.isEnabled()

    dialog.reject()
    ponowne = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(ponowne)
    qtbot.waitUntil(lambda: ponowne._tabela.rowCount() == 0, timeout=5000)


def test_okno_listy_podaje_id_pozycji_i_oznacza_likwidacje(qtbot, przygotuj, monkeypatch):
    """Okno pokazuje w pierwszej kolumnie numer pozycji, po którym usługa ją likwiduje (`id`), a nie liczbę
    porządkową `lp`. Pozycja zlikwidowana ma w nazwie dopisek „(zlikwidowana)”, żeby była widoczna w liście.
    Ręcznie: wiersz z `lp` 7 i `id` 1 (pierwszy wstawiony w bazie) pokazuje „1”, a nie „7”.
    Na starym kodzie okno pokazuje `lp`, więc asercja na „1” pada."""
    cfg, watek, sciezka_bazy = przygotuj()
    conn = db.polacz(sciezka_bazy)
    try:
        conn.execute(
            "INSERT INTO wyposazenie (lp, data_nabycia, data_przyjecia, numer_dowodu_zakupu, nazwa, cena_nabycia, "
            "data_likwidacji, przyczyna_likwidacji) VALUES (7, '2026-03-02', '2026-03-05', 'FV 12/03/2026', "
            "'Monitor 27 cali', '1200.00', '2026-09-30', 'zużycie')"
        )
        conn.commit()
    finally:
        conn.close()
    dialog = dialogi_modul.WyposazenieDialog(cfg, watek)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog._tabela.rowCount() == 1, timeout=5000)

    assert dialog._tabela.item(0, 0).text() == "1"
    assert "zlikwidowana" in dialog._tabela.item(0, 1).text()
