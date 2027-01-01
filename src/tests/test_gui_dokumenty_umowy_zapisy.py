"""Ekran „Dokumenty”: rejestr umów i polis przez prawdziwy `WatekBazy`.

Okno dodaje umowę (z skanem i bez), czyta rejestr i zamyka umowę po numerze, tymi samymi
adapterami co CLI `umowy`. Dowód to wiersz w tabeli `umowa`, wpis w `dziennik_zdarzen` albo
odmowa usługi, która nie zmienia bazy. Formularz nie ma wartości domyślnych: puste wymagane
pole zatrzymuje go komunikatem.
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
from eliczydlo.gui.formularz_zapisu import FormularzZapisu
from eliczydlo.gui.screens import dokumenty as ekran_modul
from eliczydlo.gui.screens.dokumenty import EkranDokumenty
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import umowy as uslugi_umowy
from tests.stare_fikstury import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

ROK = 2026


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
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
    """Fabryka: baza z właścicielem, opcjonalnie z jedną umową, i uruchomiony wątek bazy."""
    watki: list[WatekBazy] = []

    def przygotuj_watek(*, z_umowa: bool = False) -> tuple[Konfiguracja, WatekBazy, Path]:
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn)
        if z_umowa:
            uslugi_umowy.dodaj_umowe(
                cfg,
                conn,
                kontekst=kontekst_testowy("zasiew rejestru umów"),
                rodzaj="umowa",
                nazwa="OC działalności",
                data_wygasniecia_tekst="2027-06-30",
                bezterminowa=False,
                kontrahent="Ubezpieczyciel Testowy",
                numer="POL-1",
            )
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
        ekran_modul.QMessageBox,
        "information",
        lambda _rodzic, _tytul, tresc: komunikaty.append(tresc),
    )
    return komunikaty


def _przechwyc_odmowy(monkeypatch) -> list[str]:
    odmowy: list[str] = []
    monkeypatch.setattr(
        ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek))
    )
    return odmowy


def _czekaj_na_odczyt(qtbot, pomost_zadan, ekran: EkranDokumenty, oczekiwane: int) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_UMOWY, timeout=5000):
        ekran._odswiez_umowy()
    qtbot.waitUntil(lambda: ekran._tabela_umow.rowCount() == oczekiwane, timeout=5000)


# --- formularz ---


def test_formularz_umowy_nie_podstawia_zadnej_wartosci(qtbot):
    dialog = FormularzZapisu("Dodaj umowę albo polisę", ekran_modul._POLA_UMOWY)
    qtbot.addWidget(dialog)
    assert set(dialog.wartosci().values()) == {""}


def test_pusty_formularz_umowy_zatrzymuje_sie_na_wymaganych_polach(qtbot, monkeypatch):
    dialog = FormularzZapisu("Dodaj umowę albo polisę", ekran_modul._POLA_UMOWY)
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "warning", lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc)
    )
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and ostrzezenia[0].startswith("Uzupełnij: ")
    assert "Rodzaj" in ostrzezenia[0]
    assert "Nazwa" in ostrzezenia[0]
    assert "Bezterminowa" in ostrzezenia[0]
    # Kontrahent, numer i uwagi są opcjonalne, więc brak nie blokuje formularza.
    assert "Kontrahent" not in ostrzezenia[0]
    assert "Numer" not in ostrzezenia[0]


# --- ekran: zapisy i odczyt przez WatekBazy ---


def test_odczyt_pokazuje_umowy_z_rejestru(qtbot, przygotuj, pomost_zadan):
    cfg, watek, _ = przygotuj(z_umowa=True)
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 1)

    assert ekran._tabela_umow.item(0, 1).text() == "umowa"
    assert ekran._tabela_umow.item(0, 2).text() == "OC działalności"
    assert ekran._tabela_umow.item(0, 3).text() == "Ubezpieczyciel Testowy"
    assert ekran._tabela_umow.item(0, 5).text() == "2027-06-30"
    assert ekran._tabela_umow.item(0, 6).text() == "otwarta"


def test_pokazanie_ekranu_czyta_rejestr_bez_przycisku(qtbot, przygotuj):
    cfg, watek, _ = przygotuj(z_umowa=True)
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    # `showEvent` zleca odczyt przy pierwszym pokazaniu, bez klikania „Odśwież umowy”.
    ekran.show()
    qtbot.waitUntil(lambda: ekran._tabela_umow.rowCount() == 1, timeout=5000)


def test_dodanie_umowy_zapisuje_wiersz_i_wpis_dziennika(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 0)

    _formularz_zaakceptowany(
        monkeypatch,
        {
            "rodzaj": "polisa",
            "nazwa": "OC działalności",
            "bezterminowa": "nie",
            "wygasa": "2027-06-30",
            "kontrahent": "Ubezpieczyciel Testowy",
            "numer": "POL-2",
            "uwagi": "",
        },
    )
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty[0].startswith("Zapisano umowę nr ")
    wiersze = _zapytanie(
        sciezka_bazy,
        "SELECT rodzaj, nazwa, kontrahent, numer, data_wygasniecia, dokument_id FROM umowa",
    )
    assert wiersze == [("polisa", "OC działalności", "Ubezpieczyciel Testowy", "POL-2", "2027-06-30", None)]
    dziennik = _zapytanie(
        sciezka_bazy, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'umowa_zapisana'"
    )
    assert dziennik == [(1,)]
    qtbot.waitUntil(lambda: ekran._tabela_umow.rowCount() == 1, timeout=5000)


def test_umowa_bezterminowa_zapisuje_sie_bez_daty(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 0)

    _formularz_zaakceptowany(
        monkeypatch,
        {
            "rodzaj": "umowa",
            "nazwa": "Najem biura",
            "bezterminowa": "tak",
            "wygasa": "",
            "kontrahent": "",
            "numer": "",
            "uwagi": "",
        },
    )
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert _zapytanie(sciezka_bazy, "SELECT nazwa, data_wygasniecia FROM umowa") == [
        ("Najem biura", None)
    ]


def test_umowa_bez_terminu_i_bez_bezterminowej_jest_odmowa_bez_zapisu(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 0)

    _formularz_zaakceptowany(
        monkeypatch,
        {
            "rodzaj": "umowa",
            "nazwa": "Najem biura",
            "bezterminowa": "nie",
            "wygasa": "",
            "kontrahent": "",
            "numer": "",
            "uwagi": "",
        },
    )
    odmowy = _przechwyc_odmowy(monkeypatch)
    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "Podaj datę wygaśnięcia" in odmowy[0]
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM umowa") == [(0,)]


def test_umowa_z_data_i_bezterminowa_naraz_jest_odmowa(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj()
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 0)

    _formularz_zaakceptowany(
        monkeypatch,
        {
            "rodzaj": "umowa",
            "nazwa": "Najem biura",
            "bezterminowa": "tak",
            "wygasa": "2027-06-30",
            "kontrahent": "",
            "numer": "",
            "uwagi": "",
        },
    )
    odmowy = _przechwyc_odmowy(monkeypatch)
    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "naraz" in odmowy[0]
    assert _zapytanie(sciezka_bazy, "SELECT count(*) FROM umowa") == [(0,)]


def test_skan_umowy_trafia_do_rejestru_dokumentow(qtbot, przygotuj, pomost_zadan, monkeypatch, tmp_path):
    cfg, watek, sciezka_bazy = przygotuj()
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 0)

    skan = tmp_path / "umowa-skan.pdf"
    skan.write_bytes(b"%PDF-1.4\n%skan testowy\n%%EOF\n")
    _formularz_zaakceptowany(
        monkeypatch,
        {
            "rodzaj": "umowa",
            "nazwa": "Umowa ze skanem",
            "bezterminowa": "tak",
            "wygasa": "",
            "kontrahent": "",
            "numer": "UM-SKAN-1",
            "uwagi": "",
        },
    )
    monkeypatch.setattr(ekran_modul._DodajUmoweDialog, "plik", lambda self: skan)
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._dodaj_umowe()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    wiersze = _zapytanie(
        sciezka_bazy,
        "SELECT u.dokument_id, d.encja_typ, d.encja_id FROM umowa u "
        "JOIN dokument d ON d.id = u.dokument_id",
    )
    assert len(wiersze) == 1
    dokument_id, encja_typ, encja_id = wiersze[0]
    assert dokument_id is not None
    assert encja_typ == "umowa"
    assert encja_id == _zapytanie(sciezka_bazy, "SELECT id FROM umowa")[0][0]


def test_zamkniecie_zaznaczonej_umowy_zmienia_tylko_te_umowe(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Dwie umowy, zaznaczona jest druga (wiersz 1). Zamknięcie ma zmienić tylko ją. Gdyby `_zaznaczona_umowa`
    zwracała zawsze wiersz 0, zamknięta byłaby POL-1, a testy z jedną umową tego nie wykryją."""
    cfg, watek, sciezka_bazy = przygotuj(z_umowa=True)
    conn = db.polacz(sciezka_bazy)
    uslugi_umowy.dodaj_umowe(
        cfg,
        conn,
        kontekst=kontekst_testowy("druga umowa"),
        rodzaj="umowa",
        nazwa="OC drugiej firmy",
        data_wygasniecia_tekst="2027-09-30",
        bezterminowa=False,
        kontrahent="Inny ubezpieczyciel",
        numer="POL-2",
    )
    conn.close()
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 2)

    ekran._tabela_umow.selectRow(1)
    assert ekran._przycisk_umowa_zamknij.isEnabled()
    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "question",
        lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.Yes,
    )
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._zamknij_umowe()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    zamkniecia = _zapytanie(sciezka_bazy, "SELECT numer, zamknieta_dnia FROM umowa ORDER BY id")
    assert [numer for numer, _ in zamkniecia] == ["POL-1", "POL-2"]
    assert zamkniecia[0][1] is None
    assert zamkniecia[1][1] is not None


def test_zamkniecie_umowy_zapisuje_dzien_i_wpis_dziennika(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_umowa=True)
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 1)

    ekran._tabela_umow.selectRow(0)
    assert ekran._przycisk_umowa_zamknij.isEnabled()
    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "question",
        lambda *_a, **_k: ekran_modul.QMessageBox.StandardButton.Yes,
    )
    komunikaty = _przechwyc_komunikaty(monkeypatch)
    ekran._zamknij_umowe()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty[0].startswith("Zamknięto umowę nr ")
    assert _zapytanie(sciezka_bazy, "SELECT zamknieta_dnia FROM umowa") == [
        (date.today().isoformat(),)
    ]
    assert _zapytanie(
        sciezka_bazy, "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'umowa_zamknieta'"
    ) == [(1,)]
    qtbot.waitUntil(
        lambda: ekran._tabela_umow.item(0, 6).text().startswith("zamknięta od"), timeout=5000
    )
    # Umowa zamknięta nie wraca do przycisku zamykania.
    ekran._tabela_umow.selectRow(0)
    assert not ekran._przycisk_umowa_zamknij.isEnabled()


def test_zamkniecie_umowy_bez_potwierdzenia_nic_nie_zmienia(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_umowa=True)
    ekran = EkranDokumenty(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran, 1)

    ekran._tabela_umow.selectRow(0)
    pytania: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox,
        "question",
        lambda *a, **_k: pytania.append(a[1]) or ekran_modul.QMessageBox.StandardButton.No,
    )
    wyslania: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **_k: wyslania.append(a))
    ekran._zamknij_umowe()
    # Zapis idzie przez `wyslij`, więc brak wywołania `wyslij` dowodzi, że nic nie zlecono.
    # Sam odczyt bazy zaraz po wywołaniu nie dowodzi tego: WatekBazy wykonuje zadania asynchronicznie.
    assert pytania == ["Zamknąć umowę?"]
    assert wyslania == []
    assert _zapytanie(sciezka_bazy, "SELECT zamknieta_dnia FROM umowa") == [(None,)]
