"""Ekran Środki trwałe.
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`.

Dialogi tego ekranu (`PrzyjmijSrodekDialog`, `ZaksiegujOdpisDialog`)
zbierają wartości WPISANE przez użytkownika (nazwa, wartość, stawka) —
testy end-to-end ustawiają te pola PRZED podmianą `exec`, w
przeciwieństwie do `test_gui_faktury_zakup.py`, gdzie wystarczały
domyślne wartości pól."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import dialogi_srodki_trwale as dialogi_modul
from eliczydlo.gui.screens import srodki_trwale as ekran_modul
from eliczydlo.gui.model_srodki_trwale import ModelSrodkiTrwale
from eliczydlo.gui.screens.srodki_trwale import (
    _POL_LISTA_FAKTUR,
    _POL_PRZYJMIJ,
    EkranSrodkiTrwale,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.ksiegi.amortyzacja import WynikOdpisu as WynikOdpisuBilansowego
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import srodki_trwale
from eliczydlo.kpir.srodki_trwale import WierszSrodkaTrwalego
from eliczydlo.core.kwoty import parsuj_kwote, parsuj_procent
from eliczydlo.klienci import polecenia
from eliczydlo.ksiegi import osoba
from eliczydlo.ksiegi.model import PODSTAWA_NKUP_LIMIT_ODPISU
from eliczydlo.uslugi import ksiegi as uslugi_ksiegi
from tests.conftest import exec_bez_petli, kontekst_testowy

def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )

@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    kpir_model.zapisz_remanent_poczatkowy(
        conn_setup, rok=2026, data_spisu=date(2026, 7, 14), wartosc=Decimal("0")
    )
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()

def _z_dysku(sciezka_bazy, odczyt):
    """Czyta stan bazy ŚWIEŻYM, krótkotrwałym połączeniem — nigdy przez
    `watek.conn` w chwili, gdy wątek roboczy może mieć własne zlecenie w
    locie.

    `WatekBazy.conn` jest wyłączną własnością wątku roboczego, otwartą z
    `check_same_thread=False` — wyjątek dopuszczający JEDEN dodatkowy
    wątek, nie dwa naraz. `_POL_PRZYJMIJ`/`_POL_ZAKSIEGUJ_ODPIS`/
    `_POL_ZBADZ`/`_POL_JPK_ST` (`screens/srodki_trwale.py`) kończą w
    `_wynik_gotowy`, który PO pokazaniu wyniku sam woła `self.odswiez`
    — czyli zleca jeszcze `_POL_LISTA`. Testy niżej czytające
    `watek.conn` zaraz po `waitSignal` na PIERWSZYM (jedynym oczekanym)
    sygnale nie czekają na ten doklejony `_POL_LISTA` — dokładnie ten
    kształt wyścigu dawał w `test_gui_zamkniecia.py` ~29 tys. `sqlite3.
    InterfaceError: bad parameter or other API misuse` w 3 sekundy przy
    dwóch wątkach na jednym połączeniu (pomiar osobny, poza projektem).
    Osobne połączenie do tego samego pliku jest bezpieczne — baza chodzi
    w WAL z `busy_timeout` (`core.db.polacz`), a wyłączone niejawne
    transakcje (`isolation_level=None`) sprawiają, że każdy odczyt widzi
    ostatni commit wątku roboczego."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()

def test_lista_pusta_na_starcie(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._model.rowCount() == 0

def test_ekran_ma_dokladnie_jeden_przycisk_glowny(qtbot, watek_gotowy, pomost_zadan):
    """dokładnie JEDEN przycisk na ekranie ma
    `rola="glowny"` — „Przyjmij środek trwały", jedyny zawsze włączony
    z grupy (odpis/zbądź wymagają zaznaczenia)."""
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    glowne = [
        p for p in ekran.findChildren(QPushButton) if p.property("rola") == "glowny"
    ]
    assert len(glowne) == 1, (
        f"oczekiwano dokładnie 1 przycisku z rola=glowny, jest {len(glowne)}"
    )
    assert glowne[0] is ekran._przycisk_przyjmij

def test_lista_pusta_pokazuje_zdanie_nie_nic(qtbot, watek_gotowy, pomost_zadan):
    """Stan 3: pusta
    ewidencja bez żadnego zdania obok wygląda tak samo, gdy nikt jeszcze
    nic nie przyjął, jak gdyby coś nie zadziałało. Wzorzec ten sam co
    `dokumenty.py::_pokaz_lezace`/`test_gui_dokumenty.py::test_panele_
    lezace_i_duplikaty_puste_pokazuja_zdanie_nie_pusta_tabele` — dowód
    czyta ZDANIE widoczne w widoku, nie liczbę wierszy."""
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._model.rowCount() == 0
    assert ekran._stos.currentWidget() is ekran._pusty_stan, (
        "Ewidencja bez ani jednego środka ma pokazywać PustyStan zamiast tabeli."
    )
    tekst = ekran._pusty_stan.naglowek()
    assert tekst != ""
    assert "brak" in tekst.lower()

def test_lista_niepusta_ma_puste_zdanie_werdyktu(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    assert ekran._model.rowCount() == 1
    assert ekran._stos.currentWidget() is ekran._tabela

def test_podmiot_zmieniony_czysci_werdykt_listy(qtbot, watek_gotowy, pomost_zadan):
    """Ten sam powód co `test_gui_kontrahenci.py::test_podmiot_zmieniony_
    czysci_widok`/`test_gui_dokumenty.py::test_podmiot_zmieniony_czysci_
    widok`: przełączenie podmiotu ma czyścić zdanie do `""`, nie do
    gotowego „Brak środków trwałych…" — to byłoby twierdzeniem o NOWYM
    podmiocie, zanim program go w ogóle sprawdził."""
    cfg, watek = watek_gotowy
    srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()
    assert ekran._model.rowCount() == 1

    ekran._podmiot_zmieniony("00000000")

    assert ekran._model.rowCount() == 0
    assert ekran._stos.currentWidget() is ekran._tabela, (
        "Przełączenie podmiotu nie jest POTWIERDZENIEM pustej ewidencji — "
        "ekran nie ma prawa pokazać PustyStan, zanim odpowiedź z bazy wróci."
    )

def test_model_pokazuje_wartosc_netto_i_stawke_procentowa(qtbot):
    wiersz = WierszSrodkaTrwalego(
        id=1, nazwa="Laptop", kst="491", data_przyjecia="2026-07-15",
        wartosc_poczatkowa=Decimal("12000.00"), metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"), odpis_miesieczny=Decimal("200.00"),
        dotychczasowe_odpisy=Decimal("200.00"), wartosc_netto=Decimal("11800.00"),
    )
    model = ModelSrodkiTrwale((wiersz,))
    assert model.data(model.index(0, 5), Qt.ItemDataRole.DisplayRole) == "20,00%"
    assert model.data(model.index(0, 8), Qt.ItemDataRole.DisplayRole) == "11800,00"

def test_przyjecie_srodka_trwalego_z_ekranu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    def _exec_wypelniony(self):
        self._pole_nazwa.setText("Laptop roboczy")
        self._pole_kst.setText("491")
        self._data_przyjecia.setDate(QDate(2026, 3, 5))
        self._pole_wartosc.setText("12 000,00")
        self._pole_stawka.setText("20")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.PrzyjmijSrodekDialog, "exec", _exec_wypelniony)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    # Przepływ dwuetapowy: klik zleca listę faktur zakupu (`_POL_LISTA_FAKTUR`),
    # jej wynik otwiera dialog, a zatwierdzenie dialogu zleca zapis (`_POL_PRZYJMIJ`).
    # `pomost_zadan.wyniki` zapisuje każde zakończone zlecenie, więc czekamy na
    # konkretne `id`, a nie na pierwszy sygnał (to była lista, nie zapis).
    ekran._przycisk_przyjmij.click()
    # Lista faktur ma zakończyć się wynikiem albo błędem; przy błędzie
    # asercja pokazuje jego treść, a nie ogólny timeout.
    qtbot.waitUntil(
        lambda: any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.wyniki)
        or any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.bledy),
        timeout=5000,
    )
    assert pomost_zadan.bledy == [], pomost_zadan.bledy
    qtbot.waitUntil(
        lambda: any(i == _POL_PRZYJMIJ for i, _ in pomost_zadan.wyniki),
        timeout=5000,
    )
    assert pomost_zadan.bledy == [], pomost_zadan.bledy

    import sqlite3

    # `_z_dysku`, NIE `watek.conn`: `_POL_PRZYJMIJ` sam woła w handlerze
    # `self.odswiez` — czyli zleca jeszcze `_POL_LISTA`, na które nie czekamy
    # (patrz docstring `_z_dysku`).
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute("SELECT * FROM srodek_trwaly").fetchone()

    srodek = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek is not None
    assert srodek["nazwa"] == "Laptop roboczy"
    assert Decimal(srodek["wartosc_poczatkowa"]) == Decimal("12000.00")
    assert Decimal(srodek["stawka_amortyzacji_roczna"]) == Decimal("0.20")

def test_przyjecie_bez_wyboru_daty_nie_podstawia_dzisiejszej(qtbot):
    # Data przyjęcia startuje pusta: bez wyboru zwrot to None i „Przyjmij do ewidencji” jest wyłączone.
    # Dziś: pole pokazuje dzisiejszą datę, zwrot to ta data, a przycisk jest włączony.
    dialog = dialogi_modul.PrzyjmijSrodekDialog()
    qtbot.addWidget(dialog)
    przycisk = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
    assert dialog.data_przyjecia() is None
    assert not przycisk.isEnabled()

    dialog._data_przyjecia.setDate(QDate(2026, 8, 20))
    assert przycisk.isEnabled()
    assert dialog.data_przyjecia() == date(2026, 8, 20)


def test_zbycie_bez_wyboru_daty_nie_potwierdza(qtbot):
    # Data zbycia startuje pusta: „Zbądź składnik” jest wyłączone, aż właściciel wybierze datę.
    # Dziś: pole pokazuje dzisiejszą datę i przycisk jest włączony od razu.
    wiersz = WierszSrodkaTrwalego(
        id=1,
        nazwa="Prasa",
        kst="465",
        data_przyjecia="2026-09-15",
        wartosc_poczatkowa=Decimal("40000.00"),
        metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"),
        odpis_miesieczny=Decimal("666.67"),
        dotychczasowe_odpisy=Decimal("0"),
        wartosc_netto=Decimal("40000.00"),
    )
    dialog = dialogi_modul.ZbadzSkladnikDialog(wiersz, ())
    qtbot.addWidget(dialog)
    assert not dialog.przycisk_potwierdz.isEnabled()

    dialog._data_zbycia.setDate(QDate(2026, 8, 20))
    assert dialog.przycisk_potwierdz.isEnabled()


def test_zakup_nie_srodek_bez_wyboru_faktury_nie_wiaze_pierwszej(qtbot):
    # Lista zakupów startuje bez zaznaczenia: decyzji „to nie środek” nie da się zapisać bez świadomego wyboru faktury.
    # Dziś: Qt zaznacza pierwszą pozycję, więc dialog zwraca id 1 bez udziału właściciela.
    dialog = dialogi_modul.ZakupNieSrodekDialog([(1, "FV 1"), (2, "FV 2")])
    qtbot.addWidget(dialog)
    assert dialog.faktura_zakupu_id() is None


def test_potwierdzenie_odpisu_nie_pokazuje_kwoty_wiersza(qtbot):
    # Wiersz ewidencji niesie pierwszy odpis planu, a księgowany jest odpis wskazanego miesiąca. Potwierdzenie
    # nie może podawać kwoty wiersza jako kwoty odpisu za ten miesiąc (ręcznie: 12 000 × 20 % / 12 = 200 zł).
    wiersz = WierszSrodkaTrwalego(
        id=1, nazwa="Laptop", kst="491", data_przyjecia="2026-07-15",
        wartosc_poczatkowa=Decimal("12000.00"), metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"), odpis_miesieczny=Decimal("200.00"),
        dotychczasowe_odpisy=Decimal("200.00"), wartosc_netto=Decimal("11800.00"),
    )
    dialog = dialogi_modul.ZaksiegujOdpisDialog(wiersz)
    qtbot.addWidget(dialog)
    teksty = [etykieta.text() for etykieta in dialog.findChildren(QLabel)]
    assert not any(tekst.startswith("Odpis miesięczny") for tekst in teksty), teksty


def test_blad_listy_nie_srodek_zdejmuje_zaslone(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    # Błąd listy zakupów do „nie środek” (i listy wpisów zbycia) musi zdjąć zasłonę, inaczej ekran zostaje
    # zablokowany do ponownego zbudowania okna.
    cfg, watek = watek_gotowy
    ekran = ekran_modul.EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    def _awaria(*_args, **_kwargs):
        raise RuntimeError("baza zablokowana w teście")

    monkeypatch.setattr(ekran_modul.polecenia, "faktury_zakupu_do_przyjecia_srodka", _awaria)
    monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda *_a, **_k: None)
    ekran._oznacz_nie_srodek()
    assert not ekran._przycisk_przyjmij.isEnabled()
    qtbot.waitUntil(lambda: ekran._przycisk_przyjmij.isEnabled(), timeout=5000)


@pytest.mark.parametrize(("kst", "kategoria", "uzywany"), [("491", None, True), ("741", "b", False)])
def test_przyjecie_z_okna_zapisuje_kategorie_i_uzywany(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch, kst, kategoria, uzywany
):
    # Pola, których domyślna wartość nie była sprawdzana: kategoria samochodu i „używany”. Przy 741 i kategorii b
    # limit kosztu zależy od kategorii; przy 491 używany ma minimum 24 miesiące, więc 20 % przechodzi.
    import sqlite3

    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    def _exec_wypelniony(self):
        self._pole_nazwa.setText("Składnik testowy")
        self._pole_kst.setText(kst)
        self._data_przyjecia.setDate(QDate(2026, 3, 5))
        self._pole_wartosc.setText("120 000,00")
        self._pole_stawka.setText("20")
        self._kategoria.setCurrentIndex(self._kategoria.findData(kategoria) if kategoria else 0)
        self._uzywany.setChecked(uzywany)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.PrzyjmijSrodekDialog, "exec", _exec_wypelniony)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )
    ekran._przycisk_przyjmij.click()
    qtbot.waitUntil(
        lambda: any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.wyniki)
        or any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.bledy),
        timeout=5000,
    )
    assert pomost_zadan.bledy == [], pomost_zadan.bledy
    qtbot.waitUntil(lambda: any(i == _POL_PRZYJMIJ for i, _ in pomost_zadan.wyniki), timeout=5000)
    assert pomost_zadan.bledy == [], pomost_zadan.bledy

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute("SELECT kategoria_samochodu, uzywany FROM srodek_trwaly").fetchone()

    srodek = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek is not None
    assert (srodek["kategoria_samochodu"], srodek["uzywany"]) == (kategoria, int(uzywany))


def test_przyjecie_z_okna_zapisuje_date_i_metode_degresywna(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # Data inna niż dzisiejsza i metoda z okna. Składnik 491 ma w Wykazie 30 %, a degresywna przyjmuje tylko
    # stawkę z Wykazu (art. 22k ust. 1), więc 30 % przechodzi i kolumny mają nieść dokładnie to, co wybrano.
    import sqlite3

    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    def _exec_wypelniony(self):
        self._pole_nazwa.setText("Serwer")
        self._pole_kst.setText("491")
        self._data_przyjecia.setDate(QDate(2026, 3, 5))
        self._pole_wartosc.setText("12 000,00")
        self._pole_stawka.setText("30")
        self._metoda.setCurrentIndex(self._metoda.findData("degresywna"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.PrzyjmijSrodekDialog, "exec", _exec_wypelniony)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )
    ekran._przycisk_przyjmij.click()
    qtbot.waitUntil(
        lambda: any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.wyniki)
        or any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.bledy),
        timeout=5000,
    )
    assert pomost_zadan.bledy == [], pomost_zadan.bledy
    qtbot.waitUntil(lambda: any(i == _POL_PRZYJMIJ for i, _ in pomost_zadan.wyniki), timeout=5000)
    assert pomost_zadan.bledy == [], pomost_zadan.bledy

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT data_przyjecia, metoda_amortyzacji, stawka_amortyzacji_roczna FROM srodek_trwaly"
        ).fetchone()

    srodek = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek is not None
    assert srodek["data_przyjecia"] == "2026-03-05"
    assert srodek["metoda_amortyzacji"] == "degresywna"
    assert Decimal(srodek["stawka_amortyzacji_roczna"]) == Decimal("0.30")


def test_zaksieguj_odpis_z_ekranu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_zaksieguj.isEnabled()

    def _exec_wypelniony(self):
        self._pole_miesiac.setText("2026-08")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.ZaksiegujOdpisDialog, "exec", _exec_wypelniony)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_ZAKSIEGUJ_ODPIS, ekran_modul._POL_LISTA, timeout=5000
    ):
        ekran._przycisk_zaksieguj.click()

    import sqlite3

    # `_z_dysku`, NIE `watek.conn`: odpowiedź na zaksięgowanie (i jej
    # odświeżenie listy) jest już w czekaniu wyżej, a odczyt idzie
    # świeżym połączeniem (patrz docstring `_z_dysku`).
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT * FROM kpir_wpis WHERE zrodlo_typ = 'odpis_amortyzacyjny' AND zrodlo_id = ?",
            (srodek_id,),
        ).fetchone()

    wpis = _z_dysku(sciezka_bazy, _odczyt)
    assert wpis is not None
    assert Decimal(wpis["kol15_pozostale_wydatki"]) == Decimal("200.00")

    # Inwariant eksportu audytowego (uslugi.kpir.zaksieguj_odpis_i_eksportuj) —
    # eksport księgi za 2026 istnieje na dysku po zaksięgowaniu z ekranu.
    plik_eksportu = cfg.sciezka("eksport") / "kpir-2026.csv"
    assert plik_eksportu.is_file()

def test_zmiana_stawki_na_rok_z_ekranu_zapisuje_stawke_za_rok(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    # KŚT 803 ma w Wykazie 14 %. Podwyższenie do 20 % z przypadkiem „szybki_postep” (art. 22i ust. 2)
    # dotyczy tej grupy, a zeznanie za 2027 rok ma termin 30.04.2028, więc zmiana jest w terminie.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Maszyna",
        kst="803",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("100000"),
        stawka_amortyzacji_roczna=Decimal("0.14"),
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_stawka.isEnabled()

    def _exec_wypelniony(self):
        self._pole_rok.setText("2027")
        self._pole_stawka.setText("20")
        self._przypadek.setCurrentIndex(self._przypadek.findData("szybki_postep"))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.ZmienStawkeDialog, "exec", _exec_wypelniony)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_ZMIEN_STAWKE, ekran_modul._POL_LISTA, timeout=5000
    ):
        ekran._przycisk_stawka.click()

    import sqlite3

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT rok, stawka, podstawa FROM srodek_stawka_roku WHERE srodek_trwaly_id = ?",
            (srodek_id,),
        ).fetchone()

    wiersz = _z_dysku(sciezka_bazy, _odczyt)
    assert wiersz is not None
    assert wiersz["rok"] == 2027
    assert Decimal(wiersz["stawka"]) == Decimal("0.20")
    assert wiersz["podstawa"] == "szybki_postep"


def test_pokaz_plan_odpisow_otwiera_dialog(qtbot, watek_gotowy, pomost_zadan, monkeypatch):
    cfg, watek = watek_gotowy
    srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_plan.isEnabled()

    wywolania = []
    monkeypatch.setattr(
        dialogi_modul.PlanOdpisowDialog,
        "exec",
        lambda self: wywolania.append(self) or QDialog.DialogCode.Accepted,
    )

    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran._przycisk_plan.click()

    assert len(wywolania) == 1
    dialog_pokazany = wywolania[0]
    assert "Laptop roboczy" in dialog_pokazany.windowTitle()

# --- Zbycie i metadane JPK_ST --------------------------------

def test_zbadz_skladnik_z_ekranu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    """Zbycie jest NIEODWRACALNE (`kpir.zbycie_niemozliwe` przy powtórce)
    — ten sam wzorzec dowodu co zamknięcie miesiąca/roku:
    klik -> mutacja w bazie wątku, sprawdzona po fakcie."""
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    # Jedyny odpis do miesiąca zbycia włącznie — inaczej `zbadz_skladnik`
    # odmówi (`kpir.zbycie_niemozliwe`, brakujące raty).
    srodki_trwale.zaksieguj_odpis(watek.conn, srodek_id, "2026-08")

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_zbadz.isEnabled()

    # Prawdziwy `exec`: pola wypełnia się przed kliknięciem, a okno czyta je dopiero po `exec`. Sprzedaż bez
    # faktury z programu musi mieć przychód: 0,00 bez wpisu KPiR to odmowa `kpir.zbycie_bez_przychodu`.
    def _wypelnij(okno):
        okno._data_zbycia.setDate(QDate(2026, 8, 20))
        okno._przyczyna.setCurrentIndex(okno._przyczyna.findData("S"))
        okno._pole_dokument.setText("Faktura sprzedaży nr 1/2026")
        okno._pole_przychod.setText("3000,00")

    monkeypatch.setattr(dialogi_modul.ZbadzSkladnikDialog, "exec", exec_bez_petli(_wypelnij))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    # Zbycie zleca trzy polecenia: odczyt wpisów faktur (krok przed dialogiem),
    # samo zbycie i odświeżenie listy. Czekamy na komplet, nie na pierwszy wynik.
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA_WPISOW_ZBYCIA,
        ekran_modul._POL_ZBADZ,
        ekran_modul._POL_LISTA,
        timeout=5000,
    ):
        ekran._przycisk_zbadz.click()

    import sqlite3

    # `_z_dysku`, NIE `watek.conn`: odpowiedź na zbycie (i jej odświeżenie listy)
    # jest już w czekaniu wyżej, a odczyt idzie świeżym połączeniem (patrz docstring
    # `_z_dysku`).
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_id,)
        ).fetchone()

    srodek = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek["data_zbycia"] == "2026-08-20"
    assert srodek["przyczyna_zbycia"] == "S"

    def _odczyt_wylaczen(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT przychod FROM wylaczenie_ze_skladki WHERE srodek_trwaly_id = ?",
            (srodek_id,),
        ).fetchall()

    # Kwota z formularza wchodzi do wyłączenia z podstawy składki bez zmian.
    wylaczenia = _z_dysku(sciezka_bazy, _odczyt_wylaczen)
    assert [Decimal(w["przychod"]) for w in wylaczenia] == [Decimal("3000")]

def test_zbadz_skladnik_likwidacja_zapisuje_przyczyne_i_koszt_z_ekranu(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    # Przyczyna „inne” i powód „likwidacja” z okna. Laptop 12 000 zł, stawka 20 %, odpis w sierpniu to 200,00 zł
    # (12 000 × 20 % / 12). Zbycie 20.08 bez przychodu: koszt to wartość niezamortyzowana 12 000 − 200 = 11 800,00 zł
    # w kol. 15 wpisu KPiR, a przychód zostaje 0,00. Okno nie może podawać przyczyny „S” na sztywno.
    import sqlite3

    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(watek.conn, srodek_id, "2026-08")

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_zbadz.isEnabled()

    def _wypelnij(okno):
        okno._data_zbycia.setDate(QDate(2026, 8, 20))
        okno._przyczyna.setCurrentIndex(okno._przyczyna.findData("I"))
        okno._powod_innego.setCurrentIndex(okno._powod_innego.findData("likwidacja"))
        okno._pole_dokument.setText("Protokół likwidacji nr 3/2026")
        okno._pole_przychod.setText("0,00")

    monkeypatch.setattr(dialogi_modul.ZbadzSkladnikDialog, "exec", exec_bez_petli(_wypelnij))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA_WPISOW_ZBYCIA,
        ekran_modul._POL_ZBADZ,
        ekran_modul._POL_LISTA,
        timeout=5000,
    ):
        ekran._przycisk_zbadz.click()

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        srodek = c.execute("SELECT przyczyna_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)).fetchone()
        wpis = c.execute(
            "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE zrodlo_typ = 'dowod_wewnetrzny' AND zrodlo_id = ? ORDER BY id DESC LIMIT 1",
            (srodek_id,),
        ).fetchone()
        return srodek, wpis

    srodek, wpis = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek["przyczyna_zbycia"] == "I"
    assert (Decimal(wpis["kol10_pozostale_przychody"]), Decimal(wpis["kol15_pozostale_wydatki"])) == (
        Decimal("0"),
        Decimal("11800"),
    )


def test_zbadz_skladnik_likwidacja_samochodu_z_ekranu_przekazuje_odpowiedz_o_ubezpieczeniu(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    # Ciężarówka 60 000 zł, KŚT 742, 20 %: rata 1 000,00 zł, odpis za sierpień zaksięgowany. Likwidacja 20.08 z okna
    # z odpowiedzią „tak” (był objęty ubezpieczeniem dobrowolnym): koszt to 60 000 − 1 000 = 59 000,00 zł w kol. 15, a odpowiedź
    # trafia do ewidencji. Okno tylko przekazuje odpowiedź do usługi, nie ocenia jej.
    import sqlite3

    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Ciężarówka",
        kst="742",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("60000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(watek.conn, srodek_id, "2026-08")

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_zbadz.isEnabled()

    def _wypelnij(okno):
        okno._data_zbycia.setDate(QDate(2026, 8, 20))
        okno._przyczyna.setCurrentIndex(okno._przyczyna.findData("I"))
        okno._powod_innego.setCurrentIndex(okno._powod_innego.findData("likwidacja"))
        okno._ubezpieczony.setCurrentIndex(okno._ubezpieczony.findData(True))
        okno._pole_dokument.setText("Protokół likwidacji nr 3/2026")
        okno._pole_przychod.setText("0,00")

    monkeypatch.setattr(dialogi_modul.ZbadzSkladnikDialog, "exec", exec_bez_petli(_wypelnij))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA_WPISOW_ZBYCIA,
        ekran_modul._POL_ZBADZ,
        ekran_modul._POL_LISTA,
        timeout=5000,
    ):
        ekran._przycisk_zbadz.click()

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        srodek = c.execute(
            "SELECT przyczyna_zbycia, ubezpieczony_przy_zbyciu FROM srodek_trwaly WHERE id = ?", (srodek_id,)
        ).fetchone()
        wpis = c.execute(
            "SELECT kol10_pozostale_przychody, kol15_pozostale_wydatki FROM kpir_wpis "
            "WHERE zrodlo_typ = 'dowod_wewnetrzny' AND zrodlo_id = ? ORDER BY id DESC LIMIT 1",
            (srodek_id,),
        ).fetchone()
        return srodek, wpis

    srodek, wpis = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek["przyczyna_zbycia"] == "I"
    assert srodek["ubezpieczony_przy_zbyciu"] == 1
    assert (Decimal(wpis["kol10_pozostale_przychody"]), Decimal(wpis["kol15_pozostale_wydatki"])) == (
        Decimal("0"),
        Decimal("59000"),
    )


def test_zbadz_skladnik_z_ekranu_wskazuje_wpis_faktury_z_kpir(
    qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch
):
    """Sprzedaż z faktury z programu: okno pokazuje wpisy KPiR faktur sprzedaży,
    wybrany wpis idzie do zbycia jako `przychod_z_kpir_wpisu_id` i jego przychód
    wychodzi z podstawy składki. Kwoty: 3 000,00 z faktury na wpisie KPiR."""
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )
    srodki_trwale.zaksieguj_odpis(watek.conn, srodek_id, "2026-08")
    # Faktura sprzedaży, z której idzie przychód (zrodlo_id=4): K_3A bierze z niej numer dowodu.
    watek.conn.execute(
        "INSERT INTO faktura_sprzedazy (id, numer, rok, nr_w_roku) VALUES (4, 'FV/2026/4', 2026, 4)"
    )
    watek.conn.commit()
    wpis_faktury = kpir_model.zaksieguj_przychod(
        watek.conn,
        rok=2026,
        miesiac="2026-08",
        data_zdarzenia=date(2026, 8, 20),
        kraj_kontrahenta="PL",
        nip_kontrahenta="1234567890",
        nazwa_kontrahenta="Nabywca sp. z o.o.",
        opis="Faktura FV/2026/4",
        kwota_netto=Decimal("3000"),
        nip_pracodawcow=[],
        zrodlo_id=4,
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()
    ekran._tabela.selectRow(0)

    pozycje_listy: list[int] = []

    def _wypelnij(okno):
        pozycje_listy.append(okno._wpis_faktury.count())
        okno._wpis_faktury.setCurrentIndex(1)
        okno._data_zbycia.setDate(QDate(2026, 8, 20))
        okno._przyczyna.setCurrentIndex(okno._przyczyna.findData("S"))
        okno._pole_dokument.setText("Faktura sprzedaży nr FV/2026/4")
        okno._pole_przychod.setText("3000,00")

    monkeypatch.setattr(dialogi_modul.ZbadzSkladnikDialog, "exec", exec_bez_petli(_wypelnij))
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    # Zbycie zleca trzy polecenia: odczyt wpisów faktur (krok przed dialogiem),
    # samo zbycie i odświeżenie listy. Czekamy na komplet, nie na pierwszy wynik.
    with pomost_zadan.czekaj_na(
        qtbot,
        ekran_modul._POL_LISTA_WPISOW_ZBYCIA,
        ekran_modul._POL_ZBADZ,
        ekran_modul._POL_LISTA,
        timeout=5000,
    ):
        ekran._przycisk_zbadz.click()

    # Pierwsza pozycja to „bez faktury z programu”, druga to jedyny wpis faktury.
    assert pozycje_listy == [2]

    def _odczyt(c):
        zbycie = c.execute(
            "SELECT data_zbycia FROM srodek_trwaly WHERE id = ?", (srodek_id,)
        ).fetchone()[0]
        wylaczenie = c.execute(
            "SELECT przychod, kpir_wpis_id FROM wylaczenie_ze_skladki WHERE srodek_trwaly_id = ?",
            (srodek_id,),
        ).fetchone()
        return zbycie, wylaczenie

    zbycie, wylaczenie = _z_dysku(sciezka_bazy, _odczyt)
    assert zbycie == "2026-08-20"
    przychod, wpis = wylaczenie
    assert (Decimal(przychod), wpis) == (Decimal("3000"), wpis_faktury)


def test_zbadz_dialog_mowi_co_znaczy_zero_i_kwota_czesci_i_skad_jest_wpis(qtbot):
    """Okno mówi to samo co strona: przy wpisie z listy 0,00 to cały wpis, a kwota to część.
    Pozycja ręczna na liście ma napis o pochodzeniu, żeby nie wyglądała jak faktura z programu."""
    wiersz = WierszSrodkaTrwalego(
        id=1,
        nazwa="Prasa",
        kst="465",
        data_przyjecia="2026-09-15",
        wartosc_poczatkowa=Decimal("40000.00"),
        metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"),
        odpis_miesieczny=Decimal("666.67"),
        dotychczasowe_odpisy=Decimal("0"),
        wartosc_netto=Decimal("40000.00"),
    )
    reczny = srodki_trwale.WpisFakturyDoZbycia(
        id=5,
        miesiac="2026-09",
        dowod="Dowód 3/2026",
        opis="Sprzedaż prasy na umowę",
        przychod=Decimal("20000"),
        dostepny=Decimal("20000"),
        reczny=True,
    )
    dialog = dialogi_modul.ZbadzSkladnikDialog(wiersz, (reczny,))
    qtbot.addWidget(dialog)

    napisy = [etykieta.text() for etykieta in dialog.findChildren(QLabel)]
    assert any("0,00 znaczy cały wpis" in napis and "część" in napis for napis in napisy)
    assert "wpis ręczny" in dialog._wpis_faktury.itemText(1)


def test_bramka_zbadz_wylaczona_dla_juz_zbytego(qtbot, watek_gotowy):
    """Bramka widoczna PRZED kliknięciem (punkt 1 — ta sama
    zasada zastosowana tu): składnik już zbyty pokazuje przycisk
    wyłączony z powodem, nie okno błędu po kliknięciu."""
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    zbyty = WierszSrodkaTrwalego(
        id=1,
        nazwa="Zbyty laptop",
        kst="491",
        data_przyjecia="2026-01-01",
        wartosc_poczatkowa=Decimal("1000.00"),
        metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"),
        odpis_miesieczny=Decimal("16.67"),
        dotychczasowe_odpisy=Decimal("16.67"),
        wartosc_netto=Decimal("983.33"),
        data_zbycia="2026-03-15",
        przyczyna_zbycia="S",
    )
    ekran._model.ustaw_wiersze((zbyty,))
    ekran._tabela.selectRow(0)

    assert not ekran._przycisk_zbadz.isEnabled()
    assert "2026-03-15" in ekran._przycisk_zbadz.toolTip()
    # Metadane JPK_ST opisują NABYCIE, nie los składnika dziś — zostają
    # dostępne nawet dla już zbytego.
    assert ekran._przycisk_jpk_st.isEnabled()

def test_uzupelnij_metadane_jpk_st_z_ekranu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # `tmp_path` jest tym samym obiektem, którego `watek_gotowy` użył do
    # zbudowania `sciezka_bazy` (fixture funkcyjny — jeden `tmp_path` na
    # test) — odtworzone tu wyłącznie do odczytu przez `_z_dysku`.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)
    assert ekran._przycisk_jpk_st.isEnabled()

    def _exec_wypelniony(self):
        self._rodzaj.setCurrentIndex(1)  # "środek trwały"
        self._sposob.setCurrentIndex(self._sposob.findData("D"))  # darowizna, zgodnie z wydatkami zero
        self._pole_data_nabycia.setText("2026-07-01")
        self._pole_dokument.setText("Faktura VAT nr 5/2026")
        self._pole_wydatki.setText("0,00")  # darowizna: wydatki na nabycie zero
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.UzupelnijDaneJpkStDialog, "exec", _exec_wypelniony)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_JPK_ST, ekran_modul._POL_LISTA, timeout=5000
    ):
        ekran._przycisk_jpk_st.click()

    import sqlite3

    # `_z_dysku`, NIE `watek.conn`: odpowiedź na JPK_ST (i jej odświeżenie listy)
    # jest już w czekaniu wyżej, a odczyt idzie świeżym połączeniem (patrz docstring
    # `_z_dysku`).
    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT * FROM srodek_trwaly WHERE id = ?", (srodek_id,)
        ).fetchone()

    srodek = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek["rodzaj_skladnika"] == "srodek_trwaly"
    assert srodek["dokument_przyjecia"] == "Faktura VAT nr 5/2026"
    assert srodek["wydatki_nabycia"] == "0.00"
    assert srodek["sposob_nabycia"] == "D"
    assert srodek["data_nabycia"] == "2026-07-01"


def test_uzupelnij_potwierdzenie_placowki_z_ekranu(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # Wiersz KST 110 bez potwierdzenia (sprzed migracji 0351): sam znacznik w formularzu zapisuje potwierdzenie
    # tym samym poleceniem co CLI i strona, a potem odpis z ekranu przestaje odmawiać.
    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    srodek_id = srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Placówka",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("500000"),
        stawka_amortyzacji_roczna=Decimal("0.025"),
    )
    watek.conn.execute("UPDATE srodek_trwaly SET kst = '110' WHERE id = ?", (srodek_id,))
    watek.conn.commit()

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)

    def _exec_bez_petli(self):
        self._placowka.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.UzupelnijDaneJpkStDialog, "exec", _exec_bez_petli)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_JPK_ST, ekran_modul._POL_LISTA, timeout=5000
    ):
        ekran._przycisk_jpk_st.click()

    def _odczyt(c):
        return c.execute(
            "SELECT potwierdzenie_placowki FROM srodek_trwaly WHERE id = ?", (srodek_id,)
        ).fetchone()

    assert _z_dysku(sciezka_bazy, _odczyt)[0] == 1


def test_uzupelnij_metadane_jpk_st_odmawia_pustego_formularza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek = watek_gotowy
    srodki_trwale.przyjmij_srodek_trwaly(
        watek.conn,
        nazwa="Laptop roboczy",
        kst="491",
        data_przyjecia=date(2026, 7, 15),
        wartosc_poczatkowa=Decimal("12000"),
        stawka_amortyzacji_roczna=Decimal("0.20"),
    )

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()

    ekran._tabela.selectRow(0)

    monkeypatch.setattr(
        dialogi_modul.UzupelnijDaneJpkStDialog, "exec", lambda self: QDialog.DialogCode.Accepted
    )
    ostrzezenia = []
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.warning",
        lambda *a, **k: ostrzezenia.append(a) or None,
    )

    liczba_wynikow_przed = len(pomost_zadan.wyniki)
    ekran._przycisk_jpk_st.click()
    qtbot.wait(50)

    assert len(ostrzezenia) == 1
    # Pusty formularz nie idzie do wątku w ogóle — sprawdzone client-side,
    # zanim cokolwiek trafiło do kolejki (nie licząc odświeżenia z setupu).
    assert len(pomost_zadan.wyniki) == liczba_wynikow_przed

# ---------------------------------------------------------------------
# Adapter odpisu rozgałęziony po rodzaju księgi
# ---------------------------------------------------------------------

def test_adapter_odpisu_na_spolce_daje_dekret_i_zero_wpisow_kpir(tmp_path) -> None:
    """To samo, co dowodzi `test_cli_srodki_trwale.py`, ale od strony
    OKNA — i bez Qt, bo rozgałęzienie stoi w adapterze
    (`gui.polecenia.zaksieguj_odpis`), a nie w widoku.

    Pozycja „Środki trwałe" w nawigacji ma domyślne `OBIE_KSIEGI`, więc
    spółka ten ekran widzi i ma prawo klikać „Zaksięguj odpis". Do
    przycisk prowadził BEZWARUNKOWO do
    `uslugi.kpir.zaksieguj_odpis_i_eksportuj`, czyli dopisywał spółce
    wiersz do `kpir_wpis` — tabeli, której ta forma prawna nie prowadzi.
    To jest i to jest liczba, która ją zamyka.

    Dowodem jest liczba wierszy w bazie, nie brak wyjątku: adapter, który
    tylko przestałby rzucać, przeszedłby asercję „nie wywaliło się" i
    zostawił usterkę na miejscu."""
    from eliczydlo.__main__ import main
    from eliczydlo.core import config as core_config
    from eliczydlo.gui import polecenia
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY, kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki dla adaptera okna"),
        nip=NIP_TESTOWY,
        nazwa="Okno sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    plik = wynik.plik_config
    for polecenie in (
        ["ksiegi", "okres", "otworz", "--nazwa", "2027",
         "--od", "2027-01-01", "--do", "2027-12-31"],
        ["ksiegi", "osoba", "ustal", "--nazwa", "Anna Testowa", "--od", "2027-01-01"],
        ["ksiegi", "konto", "zasiej", "--od", "2027-01-01"],
        ["srodki-trwale", "przyjmij", "--nazwa", "Serwer", "--kst", "491",
         "--data", "2027-01-15", "--wartosc", "12000.00", "--stawka", "0.20"],
        ["ksiegi", "amortyzacja", "stawka", "--srodek", "1", "--stawka", "0.20"],
    ):
        assert main(["--config", str(plik), *polecenie]) == 0

    cfg = core_config.wczytaj(sciezka_config=plik)
    conn = db.polacz(wynik.sciezka_bazy)
    try:
        odpis = polecenia.zaksieguj_odpis(
            cfg,
            conn,
            1,
            "2027-02",
            kontekst=kontekst_testowy("odpis z okna spółki"),
        )
    finally:
        conn.close()

    # Kształt wyniku decyduje o treści komunikatu ekranu (`_slad_odpisu`),
    # więc jest częścią kontraktu, a nie szczegółem implementacji.
    #
    # Asercja jest POZYTYWNA — na TYP i na komplet pól — a nie „czegoś
    # tu nie ma". `assert not hasattr(odpis,
    # "kpir_wpis_id")` przechodziło także dla wyniku dowolnego innego
    # kształtu, w tym dla obiektu, który nie jest odpisem w ogóle; typ
    # rozstrzyga, KTÓRA gałąź adaptera odpowiedziała.
    assert isinstance(odpis, WynikOdpisuBilansowego)
    assert odpis.dekret_id > 0
    assert odpis.odpis_id > 0
    assert odpis.srodek_trwaly_id == 1
    assert odpis.miesiac == "2027-02"
    assert odpis.konto_umorzenia

    conn = db.polacz(wynik.sciezka_bazy)
    try:
        assert conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM dekret").fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM dziennik_zdarzen "
            "WHERE operacja = 'odpis_amortyzacyjny_bilansowy'"
        ).fetchone()[0] == 1
    finally:
        conn.close()

def test_slad_odpisu_nazywa_ten_wiersz_ktory_powstal() -> None:
    """Komunikat okna po odpisie. Dwa kształty wyniku, dwa zdania —
    zdanie o `kpir_wpis` pokazane spółce byłoby obietnicą wiersza w
    tabeli, której ta operacja nie dotknęła (reguła twarda 3)."""
    from eliczydlo.gui.screens.srodki_trwale import _slad_odpisu
    from eliczydlo.ksiegi.amortyzacja import WynikOdpisu as WynikOdpisuKsiag
    from eliczydlo.uslugi.kpir import WynikOdpisu as WynikOdpisuKpir

    kpir = _slad_odpisu(WynikOdpisuKpir(kpir_wpis_id=7, eksport=[]))
    assert "kpir_wpis id=7" in kpir

    ksiegi = _slad_odpisu(
        WynikOdpisuKsiag(
            odpis_id=1,
            dekret_id=3,
            srodek_trwaly_id=1,
            miesiac="2027-02",
            kwota=Decimal("200.00"),
            konto_umorzenia="070",
        )
    )
    assert "Dekret 3" in ksiegi
    assert "Ma 070" in ksiegi
    assert "kpir_wpis" not in ksiegi


# --- Dane samochodu osobowego (KŚT 741): napęd i CO2 to dane tylko toru ksiąg handlowych ---


def test_dane_samochodu_nie_wisza_w_kpir(qtbot, watek_gotowy):
    """W JDG (KPiR) przycisk „Dane samochodu…” jest schowany. Napęd i CO2 czyta tylko tor spółki, a odpis
    od samochodu w KPiR liczy kategoria z przyjęcia, więc przycisk zapisywałby dane, których KPiR nie używa."""
    cfg, watek = watek_gotowy
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    assert ekran._przycisk_samochod.isHidden()


def test_storno_odpisu_nie_wisi_na_ksiegach_handlowych(qtbot, tmp_path):
    """Spółka na księgach handlowych nie widzi „Storno odpisu…”: storno odpisu to tor KPiR, a usługa na spółce
    zawsze odmawia. Storno dekretu robi ekran Dziennika. Przyciski, które są tylko w spółce, zostają widoczne.

    MUTACJA-DOWOD: usunięcie `setVisible(not prowadzi_ksiegi_handlowe(...))` przy `_przycisk_storno` zostawia
    przycisk widoczny i asercja o `isHidden` czerwieni się."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY, kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki dla ekranu"),
        nip=NIP_TESTOWY,
        nazwa="Okno sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    try:
        ekran = EkranSrodkiTrwale(cfg, watek)
        qtbot.addWidget(ekran)
        assert ekran._przycisk_storno.isHidden()
        assert not ekran._przycisk_samochod.isHidden()
        assert ekran._przycisk_wyposazenie.isHidden()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _spolka_watek(qtbot, tmp_path):
    """Spółka z księgami handlowymi i działający wątek bazy, do testów przycisków tylko spółki."""
    from eliczydlo.core import config as core_config
    from eliczydlo.uslugi import inicjacja
    from tests.conftest import NIP_TESTOWY, kontekst_testowy

    wynik = inicjacja.zaloz_podmiot(
        tmp_path / "spolka",
        kontekst=kontekst_testowy("założenie spółki dla ekranu naprawy"),
        nip=NIP_TESTOWY,
        nazwa="Okno naprawy sp. z o.o.",
        data_rozpoczecia=date(2027, 1, 1),
        forma_prawna="sp_zoo",
    )
    cfg = core_config.wczytaj(sciezka_config=wynik.plik_config)
    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek


def _plan_naprawy_fikcyjny(*, naprawy: tuple = (), tekst: str = "Plan z usługi."):
    """Plan z prawdziwej klasy usługi, bez odpisów w bazie: okno tylko pokazuje tekst i przekazuje kod."""
    from eliczydlo.uslugi.ksiegi import PlanNaprawyLimitu

    return PlanNaprawyLimitu(
        srodek_trwaly_id=1,
        naprawy=naprawy,
        decyzje=(),
        zamkniete=(),
        bez_reguly=(),
        reczne=(),
        kod="0123456789ab",
        dane={},
        tekst=tekst,
    )


def test_naprawa_limitu_przycisk_jest_tylko_w_spolce(qtbot, tmp_path):
    cfg, watek = _spolka_watek(qtbot, tmp_path)
    try:
        ekran = EkranSrodkiTrwale(cfg, watek)
        qtbot.addWidget(ekran)
        assert not ekran._przycisk_naprawa.isHidden()
        assert not ekran._przycisk_naprawa.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _skladnik_z_odpisem_bez_nkup(cfg, conn, *, bez_napedu: bool = False) -> int:
    """Spółka z okresem 2027, planem kont i osobą odpowiedzialną. Składnik KŚT 741 za 300 000 zł, stawka 20 %,
    napęd elektryczny, odpis lutego 2027 zaksięgowany z nkup, a nkup usuwa się wprost, jak przy odpisie sprzed napędu.
    Ręcznie: rata 300 000 × 0,20 / 12 = 5 000 zł; udział 225 000 / 300 000 = 0,75; koszt 3 750 zł; nkup 1 250 zł.
    `bez_napedu` zdejmuje napęd i odpowiedź o samochodzie osobowym."""
    kontekst = kontekst_testowy("przygotowanie ksiąg okna naprawy")
    uslugi_ksiegi.otworz_okres_obrotowy(
        conn, kontekst=kontekst, nazwa="2027", data_od=date(2027, 1, 1), data_do=date(2027, 12, 31)
    )
    uslugi_ksiegi.zasiej_plan_kont(conn, kontekst=kontekst, obowiazuje_od=date(2027, 1, 1))
    osoba.ustal(conn, nazwa="Anna Testowa", od=date(2027, 1, 1))
    srodek = polecenia.przyjmij_srodek_trwaly(
        cfg,
        conn,
        kontekst=kontekst,
        nazwa="Samochód",
        kst="741",
        data_przyjecia=date(2027, 1, 15),
        wartosc_poczatkowa=parsuj_kwote("300000"),
        stawka_amortyzacji_roczna=parsuj_procent("20"),
        kategoria_samochodu=None,
    )
    uslugi_ksiegi.ustal_stawke_amortyzacji_bilansowej(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek, stawka=Decimal("0.20")
    )
    uslugi_ksiegi.ustaw_dane_samochodu(
        conn, kontekst=kontekst, srodek_trwaly_id=srodek, emisja_co2=None, naped="elektryczny"
    )
    uslugi_ksiegi.zaksieguj_odpis_amortyzacyjny(conn, kontekst=kontekst, srodek_trwaly_id=srodek, miesiac="2027-02")
    conn.execute("DELETE FROM roznica_podatkowa WHERE rodzaj = 'nkup'")
    if bez_napedu:
        conn.execute(
            "UPDATE srodek_trwaly SET naped_samochodu = NULL, emisja_co2 = NULL, samochod_osobowy = NULL WHERE id = ?",
            (srodek,),
        )
    conn.commit()
    return srodek


def _ekran_z_wierszem(qtbot, cfg, watek, pomost_zadan) -> EkranSrodkiTrwale:
    # Wątek spółki powstaje w teście, a nie w fiksturze, więc pomost trzeba do niego podłączyć przed pierwszym zadaniem.
    pomost_zadan.sledz(watek)
    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)
    with qtbot.waitSignal(pomost_zadan.wynik_gotowy, timeout=5000):
        ekran.odswiez()
    ekran._tabela.selectRow(0)
    return ekran


def test_podglad_naprawy_pokazuje_tekst_uslugi_a_anulowanie_nic_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    cfg, watek = _spolka_watek(qtbot, tmp_path)
    try:
        srodek = _skladnik_z_odpisem_bez_nkup(cfg, watek.conn)
        ekran = _ekran_z_wierszem(qtbot, cfg, watek, pomost_zadan)
        oczekiwany = uslugi_ksiegi.plan_naprawy_limitu_samochodu(watek.conn, srodek_trwaly_id=srodek).tekst
        pokazane = []

        def _anuluj(self):
            pokazane.append(self.tekst_planu.toPlainText())
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(dialogi_modul.NaprawaLimituDialog, "exec", _anuluj)
        ekran._przycisk_naprawa.click()
        qtbot.waitUntil(lambda: bool(pokazane), timeout=5000)

        assert pokazane == [oczekiwany]
        assert "Do naprawy programem" in oczekiwany
        assert watek.conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0] == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zatwierdzenie_naprawy_zapisuje_nkup_z_podgladu_na_bazie(qtbot, tmp_path, pomost_zadan, monkeypatch):
    cfg, watek = _spolka_watek(qtbot, tmp_path)
    try:
        srodek = _skladnik_z_odpisem_bez_nkup(cfg, watek.conn)
        ekran = _ekran_z_wierszem(qtbot, cfg, watek, pomost_zadan)
        monkeypatch.setattr(dialogi_modul.NaprawaLimituDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
        komunikaty = []
        monkeypatch.setattr(
            "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information",
            lambda *a, **k: komunikaty.append(a),
        )
        ekran._przycisk_naprawa.click()
        qtbot.waitUntil(lambda: bool(komunikaty), timeout=5000)

        assert komunikaty[0][1] == "Naprawa limitu zapisana"
        dekret = watek.conn.execute(
            "SELECT dekret_id FROM odpis_amortyzacyjny WHERE srodek_trwaly_id = ?", (srodek,)
        ).fetchone()[0]
        nkupy = watek.conn.execute(
            "SELECT kwota_grosze, dekret_id, podstawa_prawna FROM roznica_podatkowa WHERE rodzaj = 'nkup'"
        ).fetchall()
        # Ręcznie: 1 250,00 zł to 125000 groszy, na dekrecie odpisu, z podstawą limitu.
        assert [tuple(n) for n in nkupy] == [(125000, dekret, PODSTAWA_NKUP_LIMIT_ODPISU)]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zapis_napedu_z_oknem_pokazuje_zdanie_o_naprawie(qtbot, tmp_path, pomost_zadan, monkeypatch):
    # Odpis lutego 2027 zaksięgowany przed napędem nie ma nkup. Po zapisie napędu okno pokazuje zdanie usługi, które
    # wymienia ten miesiąc z kwotą i nazywa przycisk naprawy. Kwota jak w `_skladnik_z_odpisem_bez_nkup`: 1 250,00 zł.
    cfg, watek = _spolka_watek(qtbot, tmp_path)
    try:
        _skladnik_z_odpisem_bez_nkup(cfg, watek.conn, bez_napedu=True)
        ekran = _ekran_z_wierszem(qtbot, cfg, watek, pomost_zadan)
        monkeypatch.setattr(ekran_modul.QInputDialog, "getItem", lambda *a, **k: ("elektryczny", True))
        teksty: list[str] = []

        def _zapamietaj_tekst(self):
            teksty.append(self.findChild(QPlainTextEdit).toPlainText())
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(dialogi_modul.TekstDoOdczytuDialog, "exec", _zapamietaj_tekst)
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_SAMOCHOD, timeout=5000):
            ekran._przycisk_samochod.click()
        qtbot.waitUntil(lambda: bool(teksty), timeout=5000)

        assert len(teksty) == 1
        assert "Zapisano rodzaj napędu i emisję CO2." in teksty[0]
        assert "Odpisy za 2027-02 (1250,00 zł)" in teksty[0]
        assert "przycisk „Napraw limit samochodu…” na karcie składnika" in teksty[0]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_podgladu_zdejmuje_zaslone(qtbot, tmp_path, pomost_zadan, monkeypatch):
    cfg, watek = _spolka_watek(qtbot, tmp_path)
    try:
        _skladnik_z_odpisem_bez_nkup(cfg, watek.conn, bez_napedu=True)
        ekran = _ekran_z_wierszem(qtbot, cfg, watek, pomost_zadan)
        bledy = []
        monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda okno, wyjatek: bledy.append(wyjatek))
        ekran._przycisk_naprawa.click()
        qtbot.waitUntil(lambda: bool(bledy), timeout=5000)

        assert bledy[0].kod == "ksiegi.naped_brak"
        assert ekran._przycisk_naprawa.isEnabled()
        assert ekran._przycisk_przyjmij.isEnabled()
        assert ekran._przycisk_odswiez.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odmowa_zatwierdzenia_zdejmuje_zaslone_i_nic_nie_zapisuje(qtbot, tmp_path, pomost_zadan, monkeypatch):
    cfg, watek = _spolka_watek(qtbot, tmp_path)
    try:
        srodek = _skladnik_z_odpisem_bez_nkup(cfg, watek.conn)
        ekran = _ekran_z_wierszem(qtbot, cfg, watek, pomost_zadan)

        def _zmien_stan_i_zatwierdz(self):
            # Między podglądem a zatwierdzeniem wartość składnika spada do 200 000 zł, czyli poniżej limitu 225 000 zł:
            # nkup znika z planu i zatwierdzenie odmawia bez zapisu.
            watek.conn.execute("UPDATE srodek_trwaly SET wartosc_poczatkowa = '200000' WHERE id = ?", (srodek,))
            watek.conn.commit()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(dialogi_modul.NaprawaLimituDialog, "exec", _zmien_stan_i_zatwierdz)
        bledy = []
        monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda okno, wyjatek: bledy.append(wyjatek))
        ekran._przycisk_naprawa.click()
        qtbot.waitUntil(lambda: bool(bledy), timeout=5000)

        assert bledy[0].kod == "ksiegi.naprawa_pusta"
        assert ekran._przycisk_naprawa.isEnabled()
        assert ekran._przycisk_przyjmij.isEnabled()
        assert watek.conn.execute("SELECT COUNT(*) FROM roznica_podatkowa WHERE rodzaj = 'nkup'").fetchone()[0] == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_dialog_naprawy_bez_napraw_blokuje_zatwierdzenie_i_pokazuje_powod(qtbot):
    plan = _plan_naprawy_fikcyjny(tekst="Do naprawy programem nic. Ewidencja zgadza się z napędem.")
    dialog = dialogi_modul.NaprawaLimituDialog(plan)
    qtbot.addWidget(dialog)

    assert dialog.tekst_planu.toPlainText() == plan.tekst
    assert not dialog.przycisk_zatwierdz.isEnabled()


def test_model_pokazuje_kolumne_zbycia_z_data_i_przyczyna(qtbot):
    """Zbyty składnik ma w oknie datę zbycia i kod przyczyny, a czynny pustą komórkę.
    Bez tej kolumny sprzedany samochód wygląda jak czynny składnik (C137#6)."""
    zbyty = WierszSrodkaTrwalego(
        id=1, nazwa="Samochód", kst="741", data_przyjecia="2026-01-10",
        wartosc_poczatkowa=Decimal("90000.00"), metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"), odpis_miesieczny=Decimal("1500.00"),
        dotychczasowe_odpisy=Decimal("15000.00"), wartosc_netto=Decimal("75000.00"),
        data_zbycia="2026-10-31", przyczyna_zbycia="S",
    )
    czynny = WierszSrodkaTrwalego(
        id=2, nazwa="Laptop", kst="491", data_przyjecia="2026-07-15",
        wartosc_poczatkowa=Decimal("12000.00"), metoda_amortyzacji="liniowa",
        stawka_amortyzacji_roczna=Decimal("0.20"), odpis_miesieczny=Decimal("200.00"),
        dotychczasowe_odpisy=Decimal("200.00"), wartosc_netto=Decimal("11800.00"),
    )
    model = ModelSrodkiTrwale((zbyty, czynny))
    assert model.columnCount() == 10
    assert model.headerData(9, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole) == "Zbycie"
    assert model.data(model.index(0, 9), Qt.ItemDataRole.DisplayRole) == "2026-10-31 (S)"
    assert model.data(model.index(1, 9), Qt.ItemDataRole.DisplayRole) == ""


def _zakup_w_skrzynce_srodka(conn, cfg) -> int:
    # Faktura zakupu netto 12 000,00 zł i VAT 2 760,00 zł, zaksięgowana z flagą środka i prawem „brak”. Powyżej progu
    # koszt w KPiR jest zerowy, więc zakup czeka w skrzynce przyjęcia. Wartość minimalna środka to
    # 12 000,00 + 2 760,00 = 14 760,00 zł (cały VAT nieodliczony, brak prawa).
    from tests.conftest import kontekst_testowy
    from eliczydlo.uslugi import kpir as uslugi_kpir

    conn.execute(
        """
        INSERT INTO faktura_zakupu (
            id, nr_ksef, numer_faktury, sprzedawca_nip, sprzedawca_nazwa, nabywca_nip,
            data_wystawienia, data_przyjecia_ksef, data_nadania_numeru,
            data_trwalego_zapisu, netto, vat, brutto, waluta, sciezka_xml,
            status_walidacji_xsd
        ) VALUES (1, 'KSEF-ZAKUP-SRODEK', 'FV/ZAKUP/SRODEK', '1112223344', 'Dostawca Testowy', '1122003017',
                  '2026-08-05', '2026-08-05', '2026-08-05', '2026-08-05',
                  '12000.00', '2760.00', '14760.00', 'PLN', 'zakup.xml', 'ok')
        """
    )
    conn.commit()
    uslugi_kpir.zaksieguj_zakup_i_eksportuj(
        cfg, conn, 1, kontekst=kontekst_testowy("zakup na skrzynkę środka"), miesiac="2026-08",
        odliczenie="brak", srodek_trwaly=True,
    )
    return 1


def test_przyjecie_z_okna_wiaze_zakup_z_listy(qtbot, tmp_path, watek_gotowy, pomost_zadan, monkeypatch):
    # Zakup wybrany z listy w oknie trafia do przyjęcia jako `faktura_zakupu_id`, a po przyjęciu nie wisi już w skrzynce.
    # Liczby ręcznie: wartość 14 760,00 zł (netto 12 000,00 + VAT 2 760,00), stawka 20 %.
    import sqlite3

    from eliczydlo.uslugi import kpir as uslugi_kpir

    sciezka_bazy = tmp_path / "test.db"
    cfg, watek = watek_gotowy
    conn_setup = db.polacz(sciezka_bazy)
    try:
        faktura = _zakup_w_skrzynce_srodka(conn_setup, cfg)
    finally:
        conn_setup.close()

    ekran = EkranSrodkiTrwale(cfg, watek)
    qtbot.addWidget(ekran)

    def _exec_z_faktura(self):
        self._pole_nazwa.setText("Serwer")
        self._pole_kst.setText("491")
        self._data_przyjecia.setDate(QDate(2026, 8, 10))
        self._pole_wartosc.setText("14 760,00")
        self._pole_stawka.setText("20")
        self._faktura.setCurrentIndex(self._faktura.findData(faktura))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(dialogi_modul.PrzyjmijSrodekDialog, "exec", _exec_z_faktura)
    monkeypatch.setattr(
        "eliczydlo.gui.screens.srodki_trwale.QMessageBox.information", lambda *a, **k: None
    )
    ekran._przycisk_przyjmij.click()
    qtbot.waitUntil(
        lambda: any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.wyniki)
        or any(i == _POL_LISTA_FAKTUR for i, _ in pomost_zadan.bledy),
        timeout=5000,
    )
    assert pomost_zadan.bledy == [], pomost_zadan.bledy
    qtbot.waitUntil(lambda: any(i == _POL_PRZYJMIJ for i, _ in pomost_zadan.wyniki), timeout=5000)
    assert pomost_zadan.bledy == [], pomost_zadan.bledy

    def _odczyt(c):
        c.row_factory = sqlite3.Row
        return c.execute(
            "SELECT faktura_zakupu_id, wartosc_poczatkowa, stawka_amortyzacji_roczna FROM srodek_trwaly"
        ).fetchone()

    srodek = _z_dysku(sciezka_bazy, _odczyt)
    assert srodek is not None
    assert srodek["faktura_zakupu_id"] == faktura
    assert Decimal(srodek["wartosc_poczatkowa"]) == Decimal("14760.00")
    assert Decimal(srodek["stawka_amortyzacji_roczna"]) == Decimal("0.20")
    assert _z_dysku(sciezka_bazy, uslugi_kpir.zakupy_bez_przyjetego_srodka) == ()
