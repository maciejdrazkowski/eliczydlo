"""Ekran „Księgowość > Dziennik": zapisy dekretu, storna, bilansu otwarcia i stawki przez `WatekBazy`.

Okno wysyła te same polecenia co strona i CLI (`klienci/polecenia.py`). Dowód to skutek w bazie
(wiersz `dekret`, zapisy `zapis`, stawka w `srodek_trwaly`), nie stan przycisku. Formularz dekretu
nie ma wartości domyślnych, a dekret niezbilansowany dostaje odmowę usługi bez zapisu. Storno
bierze ID z zaznaczonego wiersza, nie z tekstu.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QScrollArea

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import formularz_zapisu as formularz_modul
from eliczydlo.gui.kontekst_powloki import KontekstPowloki
from eliczydlo.gui.formularz_zapisu import FormularzDekretu, FormularzZapisu
from eliczydlo.gui.screens import ksiegi_dziennik as ekran_modul
from eliczydlo.gui.screens.ksiegi_dziennik import EkranDziennik
from eliczydlo.klienci import polecenia as polecenia_modul
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi import dziennik, osoba
from eliczydlo.ksiegi import rozrachunki as ksiegi_rozrachunki
from eliczydlo.ksiegi.dziennik import PozycjaDekretu
from eliczydlo.uslugi import eksport as eksport_modul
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


def _czekaj_na_odczyt(qtbot, pomost_zadan, ekran: EkranDziennik) -> None:
    # `odswiez` zleca okresy, a ich wynik zleca dziennik. Czekanie na oba zapobiega temu, by drugi
    # wynik został w kolejce i wrócił w trakcie kolejnego oczekiwania.
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OKRESY, ekran_modul._POL_DZIENNIK, timeout=5000):
        ekran.odswiez()
    qtbot.waitUntil(lambda: ekran._przycisk_odswiez.isEnabled(), timeout=5000)


def _przechwyc(monkeypatch, modul, nazwa: str) -> list[str]:
    komunikaty: list[str] = []
    monkeypatch.setattr(modul.QMessageBox, nazwa, lambda _rodzic, _tytul, tresc: komunikaty.append(tresc))
    return komunikaty


def _formularz_dekretu_zaakceptowany(monkeypatch, naglowek: dict[str, str], pozycje: list[dict[str, str]]) -> None:
    """Podmienia tylko `exec`: użytkownik wpisuje pola, a `wartosci()` czyta je prawdziwie z widżetów."""

    def wpisz_i_zatwierdz(self: FormularzDekretu) -> QDialog.DialogCode:
        self.ustaw_wartosci(naglowek, pozycje)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(FormularzDekretu, "exec", wpisz_i_zatwierdz)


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


def test_zaksieguj_dekret_z_okna_zapisuje_zapisy(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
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
    # Zapisy idą z widżetów pozycji: konto, strona i kwota w groszach, w kolejności wpisania.
    assert _zapytaj(
        sciezka_bazy,
        "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = (SELECT max(id) FROM dekret) ORDER BY lp",
    ) == [("130", "Wn", 10000), ("700", "Ma", 10000)]


def test_niezbilansowany_dekret_odmawia_bez_zapisu(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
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


@pytest.mark.parametrize(
    "wyjatek_eksportu",
    [lambda: OSError(13, "Brak dostępu", "dane/eksport/dziennik.csv"), lambda: RuntimeError("eksport w teście")],
    ids=["os_error", "runtime_jako_baza_error"],
)
def test_blad_eksportu_po_zapisie_nie_otwiera_formularza_drugi_raz(
    qtbot, przygotuj, pomost_zadan, monkeypatch, wyjatek_eksportu
):
    """Dekret zapisany, a eksport po zapisie pada (plik otwarty w Excelu). Dekret jest w dzienniku raz, a formularz
    się nie otwiera ponownie: drugie OK zaksięgowałoby ten sam dekret drugi raz. Komunikat każe sprawdzić dziennik.
    Eksport, który pada (`OSError` albo `RuntimeError`), usługa zamienia na `BazaError` `eksport.po_zapisie`."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    dekrety_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0]

    otwarcia: list[int] = []

    def wpisz_i_zatwierdz(self: FormularzDekretu) -> QDialog.DialogCode:
        otwarcia.append(1)
        self.ustaw_wartosci(
            _NAGLOWEK,
            [
                {"konto": "130", "strona": "Wn", "kwota": "100,00", "opis": ""},
                {"konto": "700", "strona": "Ma", "kwota": "100,00", "opis": ""},
            ],
        )
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(FormularzDekretu, "exec", wpisz_i_zatwierdz)

    def eksport_pada(*_args, **_kwargs):
        raise wyjatek_eksportu()

    monkeypatch.setattr(eksport_modul, "_eksportuj_pliki", eksport_pada)
    bledy: list[BaseException] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: bledy.append(wyjatek))

    ekran.zaksieguj()

    qtbot.waitUntil(lambda: bool(bledy), timeout=5000)
    assert len(otwarcia) == 1
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0] == dekrety_przed + 1
    assert any("czy dekret już jest" in notatka for notatka in bledy[0].__notes__)
    assert ekran._ostatnia_proba is None


def test_storno_zaznaczonego_dekretu_zapisuje_storno(qtbot, przygotuj, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    assert ekran._przycisk_storno.isEnabled() is False  # nic nie zaznaczono
    # Wiersz 0 to bilans otwarcia; storno idzie z trzeciego wiersza (Faktura zakupu z 2026-04-05).
    ekran._tabela.selectRow(2)
    assert ekran._przycisk_storno.isEnabled()
    zaznaczony = ekran._wiersze[2]
    assert zaznaczony.data_operacji == f"{ROK}-04-05"

    dekrety_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0]
    _formularz_zaakceptowany(monkeypatch, {"data_zaksiegowania_tekst": f"{ROK}-06-30", "opis_storna": "Storno testowe"})
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.storno()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Storno zapisane jako osobny dekret; kwoty dekretu zostały zdjęte z kont."]
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0] == dekrety_przed + 1
    # Stornowany jest zaznaczony dekret, nie pierwszy w tabeli.
    assert _zapytaj(sciezka_bazy, "SELECT id FROM dekret WHERE status = 'stornowany'") == [(zaznaczony.id,)]
    storno_id = int(
        _zapytaj(sciezka_bazy, "SELECT id FROM dekret WHERE storno_do_dekretu_id = ?", (zaznaczony.id,))[0][0]
    )
    # Storno czerwone: te same konta i strony co w dekrecie, kwoty przeciwne.
    assert _zapytaj(
        sciezka_bazy,
        "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = ? ORDER BY lp",
        (storno_id,),
    ) == [("402", "Wn", -40000), ("222", "Wn", -9200), ("210.2222222222", "Ma", -49200)]


def test_uzupelnij_dowod_zaznaczonego_dekretu_zapisuje_pola(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Przycisk „Uzupełnij dowód…” jest aktywny przy zaznaczonym dekrecie i zapisuje numer, datę i typ przez
    `polecenia.uzupelnij_dowod_dekretu`. Kwoty dekretu zostają bez zmian (tabela uzupełnień ma jeden wiersz)."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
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
        _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
        ekran._tabela.selectRow(0)
        _formularz_zaakceptowany(monkeypatch, {"data_zaksiegowania_tekst": f"{ROK}-06-30", "opis_storna": "Storno zdalne"})
        komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
        ekran.storno()
        qtbot.waitUntil(lambda: bool(komunikaty), timeout=60000)
    finally:
        watek.zatrzymaj()
        watek.wait(30000)

    assert komunikaty == ["Storno zapisane jako osobny dekret; kwoty dekretu zostały zdjęte z kont."]
    # Po storno okno czyta zdanie o wpłacie łączem (`zdanie_o_wplacie_po_stornie` jest na liście odczytów serwera),
    # więc ostatnie wywołanie to odczyt; potwierdzenie sprawdzam na wywołaniu storna.
    stornowania = [w for w in watek.lacze.wywolania if w[1] == "stornuj_dekret"]
    assert len(stornowania) == 1 and stornowania[0][4] is True, stornowania
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret WHERE status = 'stornowany'")[0][0] == 1


NIP_KONTRAHENTA = "1122003017"


def _zapis_na_koncie(conn, dekret_id: int, konto: str) -> int:
    return int(
        conn.execute("SELECT id FROM zapis WHERE dekret_id = ? AND konto_numer = ?", (dekret_id, konto)).fetchone()[0]
    )


def _faktura_i_wplata_do_rozliczenia(sciezka_bazy: Path) -> tuple[int, int, int, str]:
    """Faktura 1230,00 zł na koncie kontrahenta, nazwana rozrachunkiem z terminem 1.07.2026, i wpłata gotówką
    1230,00 zł na to samo konto. Zwraca (id rozrachunku, zapis faktury, zapis wpłaty, numer konta kontrahenta)."""
    conn = db.polacz(sciezka_bazy)
    try:
        konto = ksiegi_rozrachunki.zapewnij_konto_rozrachunkowe(
            conn, nip=NIP_KONTRAHENTA, obowiazuje_od=date(2026, 1, 1), konto_syntetyczne="200"
        )
        faktura = dziennik.zaksieguj(
            conn,
            data_operacji=date(2026, 6, 1),
            data_zaksiegowania=date(2026, 6, 1),
            opis="Faktura testowa",
            pozycje=[
                PozycjaDekretu(konto, "Wn", Decimal("1230.00")),
                PozycjaDekretu("700", "Ma", Decimal("1000.00")),
                PozycjaDekretu("221", "Ma", Decimal("230.00")),
            ],
        )
        wplata = dziennik.zaksieguj(
            conn,
            data_operacji=date(2026, 6, 20),
            data_zaksiegowania=date(2026, 6, 20),
            opis="Wpłata gotówką",
            pozycje=[
                PozycjaDekretu("130", "Wn", Decimal("1230.00")),
                PozycjaDekretu(konto, "Ma", Decimal("1230.00")),
            ],
        )
        zapis_faktury = _zapis_na_koncie(conn, faktura, konto)
        zapis_wplaty = _zapis_na_koncie(conn, wplata, konto)
        rozrachunek = ksiegi_rozrachunki.otworz_rozrachunek(conn, zapis_id=zapis_faktury, termin=date(2026, 7, 1))
        conn.commit()
    finally:
        conn.close()
    return rozrachunek, zapis_faktury, zapis_wplaty, konto


def test_rozrachunki_z_okna_zdalnego_pokazuja_dane_z_kopii(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """„Rozrachunki…” na kopii z serwera idzie przez adapter `rozrachunki_i_zapisy` z listy odczytów
    lokalnych. Funkcja ekranu nie przechodzi przez łącze, więc bez tego adaptera okno odmawiało i nie
    pokazywało ani rozrachunku, ani zapisu do rozliczenia."""
    cfg, _watek_lokalny, sciezka_bazy = przygotuj(z_ksiegami=True)
    rozrachunek, zapis_faktury, zapis_wplaty, konto = _faktura_i_wplata_do_rozliczenia(sciezka_bazy)
    watek = WatekZdalnyTestowy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    watek.ustaw_powloke(KontekstPowloki(cfg.firma_nip))
    watek.router_bledow.ustaw_domyslnego(lambda _id, _wyjatek: None)
    with qtbot.waitSignal(watek.gotowy, timeout=60000):
        watek.start()
    try:
        ekran = EkranDziennik(cfg, watek)
        qtbot.addWidget(ekran)
        _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
        # Okno pokazuje listę w dialogu z przewijanym polem tylko do odczytu; test czyta tekst z tego pola.
        teksty: list[str] = []
        monkeypatch.setattr(
            ekran_modul._OknoRozrachunkow,
            "exec",
            lambda self: teksty.append(self.findChild(QPlainTextEdit).toPlainText()) or 0,
        )
        ekran.pokaz_rozrachunki()
        qtbot.waitUntil(lambda: bool(teksty), timeout=15000)
    finally:
        watek.zatrzymaj()
        watek.wait(30000)

    tekst = teksty[0]
    assert f"Rozrachunek {rozrachunek}: zapis {zapis_faktury}, konto {konto}, termin 2026-07-01" in tekst
    assert f"Zapis {zapis_wplaty}: konto {konto}" in tekst
    assert "Nie ma rozrachunków." not in tekst
    assert "Nie ma zapisów do rozliczenia." not in tekst


def test_bilans_otwarcia_bez_okresu_nie_jest_dostepny(qtbot, przygotuj, pomost_zadan):
    cfg, watek, _sciezka = przygotuj(z_ksiegami=False)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    assert ekran._przycisk_bilans.isEnabled() is False
    assert ekran._przycisk_zaksieguj.isEnabled() is False


def test_stawka_bilansowa_zapisuje_sie_w_skladniku(qtbot, przygotuj, pomost_zadan, monkeypatch):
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
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    _formularz_zaakceptowany(monkeypatch, {"srodek_trwaly_id_tekst": str(srodek_id), "stawka_tekst": "0,30"})
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.stawka()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Stawka amortyzacji bilansowej zapisana."]
    assert _zapytaj(sciezka_bazy, "SELECT stawka_amortyzacji_bilansowa FROM srodek_trwaly WHERE id = ?", (srodek_id,)) == [
        ("0.30",)
    ]


def test_stawka_z_pustym_umorzeniem_zostawia_zapisane_umorzenie(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Pole umorzenia sprzed ksiąg puste w oknie to brak informacji, nie zero: stawka 0,25 się zapisuje,
    a 2400,00 zł zapisane w składniku zostaje. Okno wysyła pusty napis z pola, jak `FormularzZapisu`."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    conn = db.polacz(sciezka_bazy)
    conn.execute(
        "INSERT INTO srodek_trwaly (nazwa, kst, data_przyjecia, wartosc_poczatkowa, "
        "stawka_amortyzacji_roczna, rodzaj_skladnika, umorzenie_bilansowe_poczatkowe) "
        "VALUES ('Komputer', '491', '2026-02-01', '12000.00', '0.20', 'srodek_trwaly', '2400.00')"
    )
    conn.commit()
    srodek_id = int(conn.execute("SELECT max(id) FROM srodek_trwaly").fetchone()[0])
    conn.close()

    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    _formularz_zaakceptowany(
        monkeypatch,
        {"srodek_trwaly_id_tekst": str(srodek_id), "stawka_tekst": "0,25", "umorzenie_poczatkowe_tekst": ""},
    )
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")
    ekran.stawka()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Stawka amortyzacji bilansowej zapisana."]
    assert _zapytaj(
        sciezka_bazy,
        "SELECT stawka_amortyzacji_bilansowa, umorzenie_bilansowe_poczatkowe FROM srodek_trwaly WHERE id = ?",
        (srodek_id,),
    ) == [("0.25", "2400.00")]


def _otworz_drugi_okres(sciezka_bazy: Path) -> None:
    """Okres 2027 po zasianym 2026: bilans otwarcia wolno wpisać tylko do okresu pierwszego."""
    conn = db.polacz(sciezka_bazy)
    try:
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst_testowy(reason="test drugiego okresu", nip=NIP_TESTOWY_SPOLKA),
            nazwa="2027",
            data_od=date(2027, 1, 1),
            data_do=date(2027, 12, 31),
        )
        conn.commit()
    finally:
        conn.close()


def test_bilans_otwarcia_w_pierwszym_okresie_jest_dostepny(qtbot, przygotuj, pomost_zadan):
    cfg, watek, _sciezka = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    assert ekran._przycisk_bilans.isEnabled() is True


def test_bilans_otwarcia_w_drugim_okresie_jest_wylaczony(qtbot, przygotuj, pomost_zadan):
    """Pokazany okres to ostatni (2027), a nie pierwszy: przycisk bilansu jest wyłączony, zapisy zostają."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    _otworz_drugi_okres(sciezka_bazy)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    assert ekran._przycisk_bilans.isEnabled() is False
    assert ekran._przycisk_zaksieguj.isEnabled() is True


def test_odmowa_dekretu_otwiera_formularz_z_tymi_samymi_wartosciami(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Użytkownik wpisuje dekret 100,00 Wn i 90,00 Ma. Usługa odmawia (niezbilansowany, różnica 10,00).
    Formularz nie zamyka się bez śladu: wraca z tymi samymi polami i pozycjami, żeby poprawić jedną kwotę."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    pozycje_zle = [
        {"konto": "130", "strona": "Wn", "kwota": "100,00", "opis": ""},
        {"konto": "700", "strona": "Ma", "kwota": "90,00", "opis": ""},
    ]
    wywolania: list[tuple[dict[str, str], list[dict[str, str]]]] = []

    def exec_formularza(self):
        if not wywolania:
            self.ustaw_wartosci(_NAGLOWEK, pozycje_zle)  # użytkownik wpisał dekret
            wywolania.append(({}, []))
            return QDialog.DialogCode.Accepted
        wywolania.append(self.wartosci())  # formularz otwarty ponownie po odmowie
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(FormularzDekretu, "exec", exec_formularza)
    odmowy: list[str] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek)))
    dekrety_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0]

    ekran.zaksieguj()

    qtbot.waitUntil(lambda: len(wywolania) == 2, timeout=5000)
    assert "niezbilansowany" in odmowy[0]
    naglowek, pozycje = wywolania[1]
    assert naglowek["data_operacji_tekst"] == f"{ROK}-06-01"
    assert naglowek["opis_dekretu"] == "Wpłata testowa"
    assert pozycje == pozycje_zle
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret")[0][0] == dekrety_przed


def test_odmowa_bilansu_otwiera_formularz_z_tymi_samymi_wartosciami(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Bilans 130 Wn 100,00 i 800 Ma 90,00: usługa odmawia, różnica 10,00. Formularz wraca z pozycjami."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=False)
    _otworz_okres_pierwszy(sciezka_bazy)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    pozycje_zle = [
        {"konto": "130", "strona": "Wn", "kwota": "100,00"},
        {"konto": "800", "strona": "Ma", "kwota": "90,00"},
    ]
    wywolania: list[tuple[dict[str, str], list[dict[str, str]]]] = []

    def exec_formularza(self):
        if not wywolania:
            self.ustaw_wartosci({"opis_bilansu": "Bilans testowy"}, pozycje_zle)
            wywolania.append(({}, []))
            return QDialog.DialogCode.Accepted
        wywolania.append(self.wartosci())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(FormularzDekretu, "exec", exec_formularza)
    odmowy: list[str] = []
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda _rodzic, wyjatek: odmowy.append(str(wyjatek)))

    ekran.bilans()

    qtbot.waitUntil(lambda: len(wywolania) == 2, timeout=5000)
    assert "niezbilansowany" in odmowy[0]
    naglowek, pozycje = wywolania[1]
    assert naglowek["opis_bilansu"] == "Bilans testowy"
    assert pozycje == pozycje_zle


def test_bilans_otwarcia_w_pierwszym_okresie_zapisuje_zapisy(qtbot, przygotuj, pomost_zadan, monkeypatch):
    """Udany bilans z okna: 130 Wn i 800 Ma po 5000,00 zł (500 000 groszy na każdej stronie). Dekret ma
    rodzaj `bilans_otwarcia`, datę pierwszego dnia okresu i opis z formularza. Program nie wpisuje kont ani
    kwot za użytkownika, więc zapisy muszą wyjść dokładnie z pozycji formularza."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=False)
    _otworz_okres_pierwszy(sciezka_bazy)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    _formularz_dekretu_zaakceptowany(
        monkeypatch,
        {"opis_bilansu": "Bilans testowy"},
        [
            {"konto": "130", "strona": "Wn", "kwota": "5000,00"},
            {"konto": "800", "strona": "Ma", "kwota": "5000,00"},
        ],
    )
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")

    ekran.bilans()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == ["Bilans otwarcia zaksięgowany."]
    assert _zapytaj(
        sciezka_bazy,
        "SELECT rodzaj, opis, data_operacji FROM dekret WHERE id = (SELECT max(id) FROM dekret)",
    ) == [("bilans_otwarcia", "Bilans testowy", f"{ROK}-01-01")]
    assert _zapytaj(
        sciezka_bazy,
        "SELECT konto_numer, strona, kwota_grosze FROM zapis WHERE dekret_id = (SELECT max(id) FROM dekret) ORDER BY lp",
    ) == [("130", "Wn", 500000), ("800", "Ma", 500000)]


def _otworz_okres_pierwszy(sciezka_bazy: Path) -> None:
    """Pierwszy okres 2026, osoba odpowiedzialna i plan kont bez bilansu otwarcia. Osoba jest potrzebna
    dopiero po bilansowaniu, więc odmowa bilansu nadal pada z bilansowania."""
    conn = db.polacz(sciezka_bazy)
    try:
        kontekst = kontekst_testowy(reason="test pierwszego okresu", nip=NIP_TESTOWY_SPOLKA)
        uslugi_ksiegi.otworz_okres_obrotowy(
            conn,
            kontekst=kontekst,
            nazwa=str(ROK),
            data_od=date(ROK, 1, 1),
            data_do=date(ROK, 12, 31),
        )
        osoba.ustal(conn, nazwa="Anna Testowa", od=date(ROK, 1, 1))
        uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(ROK, 1, 1))
        conn.commit()
    finally:
        conn.close()


def test_storno_wplaty_zostajacej_w_rejestrze_pokazuje_zdanie_w_komunikacie(
    qtbot, przygotuj, pomost_zadan, monkeypatch
):
    """Po stornie dekretu wpłaty, której nie da się usunąć, komunikat okna dopisuje zdanie: wpłata zostaje w rejestrze
    i zapłatę trzeba zaksięgować ponownie. Zdanie czyta `polecenia.zdanie_o_wplacie_po_stornie` po identyfikatorze
    stornowanego dekretu, tym samym mechanizmem co wynik storna (`wynik_gotowy`). Usługę podmieniam na stałą treść:
    jej poprawność sprawdza test usługi. Ręcznie: komunikat to zdanie storna i zdanie o wpłacie oddzielone spacją.
    Przed poprawką okno pokazuje sam komunikat, bez zdania."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow(2)
    monkeypatch.setattr(
        polecenia_modul,
        "zdanie_o_wplacie_po_stornie",
        lambda cfg_, conn, *, kontekst, dekret_id_tekst: "Wpłata 7 zostaje w rejestrze i zapłatę trzeba zaksięgować ponownie.",
    )
    _formularz_zaakceptowany(monkeypatch, {"data_zaksiegowania_tekst": f"{ROK}-06-30", "opis_storna": "Storno wpłaty"})
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")

    ekran.storno()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    assert komunikaty == [
        "Storno zapisane jako osobny dekret; kwoty dekretu zostały zdjęte z kont. "
        "Wpłata 7 zostaje w rejestrze i zapłatę trzeba zaksięgować ponownie."
    ]


def test_blad_odczytu_zdania_po_stornie_zdejmuje_zaslone_i_mowi_ze_storno_zapisane(
    qtbot, przygotuj, pomost_zadan, monkeypatch
):
    """Storno się zapisało, a odczyt zdania o wpłacie padł (np. zerwane łącze). Zasłona „Zapisywanie…” ma zejść,
    przyciski mają wrócić do stanu aktywnego, a komunikat mówi, że storno jest w dzienniku i że nie wiadomo, czy wpłata
    zostaje. Bez obsługi błędu zasłona zostawała, a błąd szedł do domyślnego odbiorcy bez komunikatu o stornie.
    Ręcznie: dekret stornowany w bazie (1 dekret), komunikat zawiera jedno zdanie o stornie i jedno o sprawdzeniu."""
    cfg, watek, sciezka_bazy = przygotuj(z_ksiegami=True)
    ekran = EkranDziennik(cfg, watek)
    qtbot.addWidget(ekran)
    _czekaj_na_odczyt(qtbot, pomost_zadan, ekran)
    ekran._tabela.selectRow(2)
    stornowane_przed = _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret WHERE status = 'stornowany'")[0][0]

    def zdanie_pada(*_args, **_kwargs):
        raise RuntimeError("łącze zerwane w teście")

    monkeypatch.setattr(polecenia_modul, "zdanie_o_wplacie_po_stornie", zdanie_pada)
    _formularz_zaakceptowany(monkeypatch, {"data_zaksiegowania_tekst": f"{ROK}-06-30", "opis_storna": "Storno wpłaty"})
    komunikaty = _przechwyc(monkeypatch, ekran_modul, "information")

    ekran.storno()

    qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)
    qtbot.waitUntil(lambda: ekran._przycisk_odswiez.isEnabled() and not ekran._zaslona.isVisibleTo(ekran), timeout=5000)
    assert _zapytaj(sciezka_bazy, "SELECT count(*) FROM dekret WHERE status = 'stornowany'")[0][0] == stornowane_przed + 1
    assert len(komunikaty) == 1
    assert komunikaty[0].startswith("Storno zapisane jako osobny dekret")
    assert "Nie udało się sprawdzić, czy wpłata zostaje w rejestrze" in komunikaty[0]
