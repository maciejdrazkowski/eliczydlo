"""Ekran „Księgowość > Dziennik": zapisy dekretu, storna, bilansu otwarcia i stawki przez `WatekBazy`.

Okno wysyła te same polecenia co strona i CLI (`klienci/polecenia.py`). Dowód to skutek w bazie
(wiersz `dekret`, zapisy `zapis`, stawka w `srodek_trwaly`), nie stan przycisku. Formularz dekretu
nie ma wartości domyślnych, a dekret niezbilansowany dostaje odmowę usługi bez zapisu. Storno
bierze ID z zaznaczonego wiersza, nie z tekstu.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QScrollArea

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import formularz_zapisu as formularz_modul
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.formularz_zapisu import FormularzDekretu, FormularzZapisu
from eliczydlo.gui.screens import ksiegi_dziennik as ekran_modul
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import NIP_TESTOWY_SPOLKA, kontekst_testowy, oznacz_podmiot
from tests.udawane_lacze_zdalne import WatekZdalnyTestowy
from tests.web.pomocnicze_ekranow import zasiej_ksiegi

ROK = 2026


def _cfg(tmp_path: Path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa sp. z o.o.", "nip": NIP_TESTOWY_SPOLKA, "forma_prawna": "sp_zoo"},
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
    """Fabryka: baza spółki z zasianymi księgami (albo pusta) i uruchomiony wątek bazy."""
    watki: list[WatekBazy] = []

    def przygotuj_watek(*, z_ksiegami: bool) -> tuple[Konfiguracja, WatekBazy, Path]:
        cfg = _cfg(tmp_path)
        sciezka_bazy = tmp_path / "test.db"
        conn = db.polacz(sciezka_bazy)
        db.migruj(conn)
        oznacz_podmiot(conn, nip=NIP_TESTOWY_SPOLKA, nazwa="Testowa sp. z o.o.")
        if z_ksiegami:
            zasiej_ksiegi(conn, NIP_TESTOWY_SPOLKA)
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


def _zapytaj(sciezka_bazy: Path, zapytanie: str, parametry: tuple = ()) -> list[tuple]:
    conn = db.polacz(sciezka_bazy)
    try:
        return [tuple(w) for w in conn.execute(zapytanie, parametry).fetchall()]
    finally:
        conn.close()


def _czekaj_na_odczyt(qtbot, watek: WatekBazy, ekran: EkranDziennik) -> None:
    with qtbot.waitSignal(watek.wynik_gotowy, timeout=5000):
        ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._przycisk_odswiez.isEnabled(), timeout=5000)


def _przechwyc(monkeypatch, modul, nazwa: str) -> list[str]:
    komunikaty: list[str] = []
    monkeypatch.setattr(modul.QMessageBox, nazwa, lambda _rodzic, _tytul, tresc: komunikaty.append(tresc))
    return komunikaty


def _formularz_dekretu_zaakceptowany(monkeypatch, naglowek: dict[str, str], pozycje: list[dict[str, str]]) -> None:
    monkeypatch.setattr(FormularzDekretu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FormularzDekretu, "wartosci", lambda self: (dict(naglowek), [dict(p) for p in pozycje]))


def _formularz_zaakceptowany(monkeypatch, wartosci: dict[str, str]) -> None:
    monkeypatch.setattr(FormularzZapisu, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(FormularzZapisu, "wartosci", lambda self: dict(wartosci))


_NAGLOWEK = {
    "data_operacji_tekst": f"{ROK}-06-01",
    "data_zaksiegowania_tekst": f"{ROK}-06-01",
    "opis_dekretu": "Wpłata testowa",
    "dokument_id_tekst": "",
    "typ_dowodu": "",
    "uzasadnienie_dowodu": "",
    "wykaz_dowodow": "",
}


# --- formularz ---


def test_formularz_dekretu_nie_podstawia_zadnej_wartosci(qtbot):
    dialog = FormularzDekretu("Nowy dekret", ekran_modul._POLA_DEKRET, z_opisem_pozycji=True)
    qtbot.addWidget(dialog)
    naglowek, pozycje = dialog.wartosci()
    assert all(wartosc == "" for wartosc in naglowek.values())
    assert pozycje == []


def test_pusty_dekret_nie_przechodzi_walidacji(qtbot, monkeypatch):
    dialog = FormularzDekretu("Nowy dekret", ekran_modul._POLA_DEKRET, z_opisem_pozycji=True)
    qtbot.addWidget(dialog)
    ostrzezenia: list[str] = []
    monkeypatch.setattr(
        formularz_modul.QMessageBox,
        "warning",
        lambda _rodzic, _tytul, tresc: ostrzezenia.append(tresc),
    )
    dialog._sprobuj_zaakceptowac()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert ostrzezenia and ostrzezenia[0].startswith("Uzupełnij: ")
    assert "Data operacji" in ostrzezenia[0]


def test_dekret_z_wieloma_pozycjami_miesci_przyciski_w_oknie_600_px(qtbot):
    """Bilans otwarcia z 30 pozycjami (2 domyślne i 28 dodanych) w oknie 600 px wysokości: pozycje idą
    w przewijanie, a OK i Anuluj zostają w oknie. Przed poprawką wiersze wypychały okno do wysokości
    ich sumy, więc przyciski wychodziły poza ekran. Oczekiwanie z układu, bez zmierzonej wysokości."""
    dialog = FormularzDekretu("Bilans otwarcia", ekran_modul._POLA_BILANS, z_opisem_pozycji=False)
    qtbot.addWidget(dialog)
    for _ in range(28):
        dialog._dodaj_pozycje()
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog.resize(700, 600)
    qtbot.wait(50)
    przyciski = dialog.findChild(QDialogButtonBox)
    assert przyciski is not None
    assert dialog.height() <= 600
    assert przyciski.geometry().bottom() < dialog.height()


def test_dekret_otwiera_sie_z_naglowkiem_i_pierwszymi_pozycjami_bez_resize(qtbot):
    """„Nowy dekret” ma otworzyć się z widocznym obszarem przewijania, w którym mieszczą się pierwsze
    pole nagłówka i dwie pierwsze pozycje. Bez własnego rozmiaru w konstruktorze przewijanie z polityką
    `Ignored` dostaje wysokość 0 i cały formularz zwija się do przycisków. Test sam nie zmienia rozmiaru."""
    dialog = FormularzDekretu("Nowy dekret", ekran_modul._POLA_DEKRET, z_opisem_pozycji=True)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    przewijanie = dialog.findChild(QScrollArea)
    assert przewijanie is not None
    obszar = przewijanie.viewport()
    pierwsze_pole = dialog._widzety[ekran_modul._POLA_DEKRET[0].klucz]
    for widzet in (pierwsze_pole, dialog._pozycje[0], dialog._pozycje[1]):
        gora = widzet.mapTo(obszar, QPoint(0, 0)).y()
        dol = widzet.mapTo(obszar, QPoint(0, widzet.height())).y()
        assert gora >= 0 and dol <= obszar.height(), (
            f"{type(widzet).__name__} poza widocznym obszarem: góra {gora}, dół {dol}, "
            f"obszar {obszar.height()} px"
        )


# --- ekran: zapisy przez WatekBazy ---


def test_zaksieguj_dekret_z_okna_zapisuje_zapisy(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, watek, ekran)
    dekrety_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0]

    _formularz_dekretu_zaakceptowany(
        monkeypatch,
        _NAGLOWEK,
        [
            {"konto": "130", "strona": "Wn", "kwota": "100,00", "opis": ""},
            {"konto": "700", "strona": "Ma", "kwota": "100,00", "opis": ""},
        ],
    )
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.zaksieguj()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Dekret zaksięgowany."]
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0] == dekrety_przed + 1


def test_niezbilansowany_dekret_odmawia_bez_zapisu(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, watek, ekran)
    dekrety_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0]

    _formularz_dekretu_zaakceptowany(
        monkeypatch,
        _NAGLOWEK,
        [
            {"konto": "130", "strona": "Wn", "kwota": "100,00", "opis": ""},
            {"konto": "700", "strona": "Ma", "kwota": "90,00", "opis": ""},
        ],
    )
    odmowy: list[str] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek)))
    ekran.zaksieguj()

    qtbot.waitUntil(lambda: bool(odmowy), timeout=5000)
    assert "niezbilansowany" in odmowy[0]
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0] == dekrety_przed


def test_storno_zaznaczonego_dekretu_zapisuje_storno(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, watek, ekran)
    assert ekran._przycisk_storno.isEnabled() is False  # nic nie zaznaczono
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_storno.isEnabled()

    dekrety_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0]
    _formularz_zaakceptowany(monkeypatch, {"data_zaksiegowania_tekst": f"{ROK}-06-30", "opis_storna": "Storno testowe"})
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.storno()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Storno zapisane jako osobny dekret; kwoty dekretu zostały zdjęte z kont."]
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0] == dekrety_przed + 1


def test_uzupelnij_dowod_zaznaczonego_dekretu_zapisuje_pola(qtbot, przygotuj, monkeypatch):
    """Przycisk „Uzupełnij dowód…” jest aktywny przy zaznaczonym dekrecie i zapisuje numer, datę i typ przez
    `polecenia.uzupelnij_dowod_dekretu`. Kwoty dekretu zostają bez zmian (tabela uzupełnień ma jeden wiersz)."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, watek, ekran)
    assert ekran._przycisk_dowod.isEnabled() is False  # nic nie zaznaczono
    ekran._tabela.selectRow(0)
    assert ekran._przycisk_dowod.isEnabled()

    kwoty_przed = _zapytaj(sciezka_bazy, "SELECT konto_numer, strona, kwota_grosze FROM zapis ORDER BY dekret_id, lp")
    _formularz_zaakceptowany(
        monkeypatch,
        {"numer_dowodu": "FZ/77", "data_dowodu_tekst": f"{ROK}-06-30", "typ_dowodu": "zewnetrzny_obcy"},
    )
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.uzupelnij_dowod()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == [ekran_modul._KOMUNIKATY_DZIENNIKA[ekran_modul._POL_DOWOD]]
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret_uzupelnienie_dowodu")[0][0] == 1
    assert _zapytaj(sciezka_bazy, "SELECT konto_numer, strona, kwota_grosze FROM zapis ORDER BY dekret_id, lp") == kwoty_przed


def test_storno_z_okna_zdalnego_idzie_z_potwierdzeniem(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Storno w oknie na kopii z serwera: zaakceptowany formularz storna jest potwierdzeniem, więc
    polecenie dochodzi do łącza z `potwierdzenie: true` i stornuje dekret NA SERWERZE. Bez owinięcia
    w `potwierdzone_w_dialogu` wątek odmawiał z `okno.brak_potwierdzenia` przed połączeniem."""
    cfg, _watek_lokalny, sciezka_bazy = przygotuj(z_ksiegami=True)
    watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    try:
        ekran = EkranDziennik(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, watek, ekran)
        ekran._tabela.selectRow(0)
        _formularz_zaakceptowany(monkeypatch, {"data_zaksiegowania_tekst": f"{ROK}-06-30", "opis_storna": "Storno zdalne"})
        komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
        ekran.storno()
        qtbot.waitUntil(lambda: bool(komunikaty), timeout=60000)
    finally:
        watek.zatrzymaj()
        watek.wait(30000)

    assert komunikaty == ["Storno zapisane jako osobny dekret; kwoty dekretu zostały zdjęte z kont."]
    ostatnie = watek.lacze.wywolania[-1]
    assert ostatnie[1] == "stornuj_dekret" and ostatnie[4] is True, ostatnie
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret WHERE status = 'stornowany'")[0][0] == 1


def test_bilans_otwarcia_bez_okresu_nie_jest_dostepny(qtbot, przygotuj):
    cfg, watek, _sciezka = przygotuj(z_ksiegami=False)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, watek, ekran)
    assert ekran._przycisk_bilans.isEnabled() is False
    assert ekran._przycisk_zaksieguj.isEnabled() is False


def test_stawka_bilansowa_zapisuje_sie_w_skladniku(qtbot, przygotuj, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    conn = db.polacz(sciezka_bazy)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika) VALUES ('Komputer', '491', '2026-02-01', '12000.00', '0.20', 'srodek_trwaly')"
    )
    conn.commit()
    srodek_id = int(conn.execute("SELECT max(id) FROM srodek_trwaly").fetchone()[0])
    conn.close()

    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, watek, ekran)
    _formularz_zaakceptowany(monkeypatch, {"srodek_trwaly_id_tekst": str(srodek_id), "stawka_tekst": "0,30"})
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.stawka()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Stawka amortyzacji bilansowej zapisana."]
    assert _zapytaj(sciezka_bazy, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)) == [
        ("0.30",)
    ]
