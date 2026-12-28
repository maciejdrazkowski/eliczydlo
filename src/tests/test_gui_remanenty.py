"""Ekran-katalog „Księgowość > Remanenty" (`gui/screens/remanenty.py`) —
.

Wzorem `test_gui_kontrola_miesiaca.py`: pełny ekran przez wątek roboczy,
fixtury z `tests.conftest` (`pomost_zadan`, `zapadka_okien_bledu`,
`oznacz_podmiot`). Czekanie na NAZWANE zlecenia — `pomost_zadan.czekaj_na`
(`tests/gui/fikstury_qt.py`): ten ekran zleca po
kliknięciu wiersza DRUGIE zadanie (`remanenty_pozycje`), więc
`waitSignal` bez `check_params_cb` zwalniałby się na pierwszym sygnale,
jakikolwiek by nie był.

Stan bazy w asercjach czytany jest „w locie", świeżym `db.polacz` po
zdarzeniu (wzorzec `_dziennik_ma_wpis_zakonczenia`) — nigdy przez
połączenie wątku roboczego.

Czego ten plik NIE sprawdza, bo ekran tego NIE MA: stanu 4 („Pusty po
filtrze") — wyszukiwania nie zbudowano, patrz blok `DECYZJA
WŁAŚCICIELA:` w docstringu `gui/screens/remanenty.py`; oraz stanu 6,
który dla remanentu (spis własny podatnika) nie występuje."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QDialog, QLabel, QPushButton

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import remanenty as ekran_remanenty
from eliczydlo.gui.screens import zamkniecia as ekran_zamkniecia
from eliczydlo.gui.screens.remanenty import EkranRemanenty
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from tests.conftest import NIP_TESTOWY, oznacz_podmiot

ROK = 2026


def _cfg(tmp_path) -> Konfiguracja:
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


# --- przygotowanie danych ----------------------------------------------


def _wstaw_remanent(
    conn: sqlite3.Connection,
    *,
    typ: str,
    data: str,
    wartosc: str,
    rok: int = ROK,
) -> int:
    kursor = conn.execute(
        "INSERT INTO remanent (rok, typ, data, wartosc) VALUES (?, ?, ?, ?)",
        (rok, typ, data, wartosc),
    )
    conn.commit()
    return int(kursor.lastrowid)


def _wstaw_pozycje(
    conn: sqlite3.Connection, remanent_id: int, *, lp: int, nazwa: str
) -> None:
    conn.execute(
        """
        INSERT INTO pozycja_remanentu
            (remanent_id, lp, nazwa, ilosc, jm, cena_jednostkowa, wartosc, zbior)
        VALUES (?, ?, ?, '1.00', 'szt.', '10.00', '10.00', 'remanent')
        """,
        (remanent_id, lp, nazwa),
    )
    conn.commit()


def _wstaw_wpis_kpir(conn: sqlite3.Connection, *, lp: int = 1) -> None:
    """Wpis w księdze roku — warunek stanu 7 (`blokada_poczatkowy`):
    remanent początkowy musiałby być pozycją nr 1, a księga ma już
    wcześniejsze wpisy (`kpir.model.zapisz_remanent_poczatkowy`)."""
    conn.execute(
        """
        INSERT INTO kpir_wpis
            (rok, lp, miesiac, data_zdarzenia, kol8_opis, zrodlo_typ)
        VALUES (?, ?, ?, ?, 'Faktura zakupu', 'faktura_zakupu')
        """,
        (ROK, lp, f"{ROK}-03", f"{ROK}-03-10"),
    )
    conn.commit()


def _zamknij_rok(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        INSERT INTO zamkniecie_roku
            (rok, suma_kontrolna, dochod_roczny, remanent_poczatkowy, remanent_koncowy)
        VALUES (?, 'suma', '0.00', '45000.00', '41250.00')
        """,
        (ROK,),
    )
    conn.commit()


# --- wątek roboczy -----------------------------------------------------


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


@pytest.fixture
def zamknij_watek():
    """Zatrzymuje wątki, które test uruchomił sam: żywy wątek przy końcu procesu przerywa Pythona kodem 134."""
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()


def _zbuduj_ekran(qtbot, cfg, watek) -> EkranRemanenty:
    ekran = EkranRemanenty(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_rok.setValue(ROK)
    return ekran


def _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran) -> None:
    with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_LISTA):
        ekran._pokaz()


# --- potwierdzenie zapisu remanentu początkowego -----------------------


def test_potwierdzenie_remanentu_poczatkowego_pokazuje_date_spisu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Zapis remanentu początkowego jest nieodwracalny, a data spisu wchodzi do KPiR jako miesiąc
    pozycji nr 1. Potwierdzenie na ekranie Remanenty ma ją pokazać przed zapisem, jak potwierdzenie
    w zamknięciu roku. Spis z 31.12 roku poprzedniego (§ 20 ust. 2 rozporządzenia) dla roku 2026
    to „Data spisu: 31.12.2025.”. Potwierdzenie zostaje odrzucone, więc nic nie idzie do bazy.

    MUTACJA-DOWOD: usunięcie `data_spisu=` przy `_PotwierdzRemanentDialog` w
    `_nowy_remanent_poczatkowy` — etykieta „Data spisu:” znika z potwierdzenia.
    """
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
    assert ekran._przycisk_nowy_poczatkowy.isEnabled()

    def formularz_spis_pusty_z_data_spisu(self):
        self._data_spisu.setDate(QDate(ROK - 1, 12, 31))
        self._pole_spis_pusty.setChecked(True)
        self._sprobuj_zatwierdzic()
        return QDialog.DialogCode.Accepted

    potwierdzenia: list[QDialog] = []

    def potwierdzenie_odrzucone(self):
        potwierdzenia.append(self)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ekran_zamkniecia._RemanentPoczatkowyDialog, "exec", formularz_spis_pusty_z_data_spisu)
    monkeypatch.setattr(ekran_zamkniecia._PotwierdzRemanentDialog, "exec", potwierdzenie_odrzucone)

    wyslane = _przechwyc_wysylke(monkeypatch, ekran)
    ekran._przycisk_nowy_poczatkowy.click()

    assert len(potwierdzenia) == 1
    teksty = [etykieta.text() for etykieta in potwierdzenia[0].findChildren(QLabel)]
    assert any("Data spisu: 31.12.2025." in tekst for tekst in teksty), teksty
    # Odrzucone potwierdzenie: żadne zlecenie nie wyszło, a baza nie ma ani remanentu, ani wpisu KPiR.
    assert wyslane == []
    conn = db.polacz(sciezka_bazy)
    try:
        assert int(conn.execute("SELECT COUNT(*) FROM remanent").fetchone()[0]) == 0
        assert int(conn.execute("SELECT COUNT(*) FROM kpir_wpis").fetchone()[0]) == 0
    finally:
        conn.close()


# --- stan 3: pusty pierwotny -------------------------------------------


def test_ekran_ma_dokladnie_jeden_przycisk_glowny(qtbot, watek_gotowy, pomost_zadan):
    """dokładnie JEDEN przycisk na ekranie ma
    `rola="glowny"` — „Nowy remanent końcowy" odblokowuje zamknięcie
    roku, więc jest bardziej konsekwentny niż „poczatkowy"/„eksportuj"."""
    cfg, watek, _ = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

    glowne = [
        p for p in ekran.findChildren(QPushButton) if p.property("rola") == "glowny"
    ]
    assert len(glowne) == 1, (
        f"oczekiwano dokładnie 1 przycisku z rola=glowny, jest {len(glowne)}"
    )
    assert glowne[0] is ekran._przycisk_nowy_koncowy


def test_stan3_brak_remanentu_poczatkowego_nazywa_skutek_dla_zamkniecia(
    qtbot, watek_gotowy, pomost_zadan
):
    """Stan 3 ekranu, wariant pierwszy: bez remanentu początkowego rok
    nie da się zamknąć, więc ekran mówi to wprost, zamiast pokazać pustą
    tabelę.

    MUTACJA-DOWOD: zamiana `—` na `0,00 zł` w kaflu przy braku
    remanentu (`_tekst_kafla`) — czyli twierdzenie „spis zrobiono i nic
    nie zawierał" tam, gdzie prawdą jest „spisu nie ma". Asercje niżej
    wymagają `—` w OBU kaflach i jawnie zakazują `0,00`."""
    cfg, watek, _ = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, cfg, watek)

    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._tabela.rowCount() == 0
    assert ekran._stos.currentWidget() is ekran._pusty_stan, (
        "Brak OBU remanentów ma pokazywać PustyStan zamiast tabeli."
    )
    assert "Brak remanentu początkowego dla roku 2026" in ekran._pusty_stan.naglowek()
    assert "nie da się zamknąć roku" in ekran._pusty_stan.naglowek()
    assert "—" in ekran._kafel_poczatkowy.text()
    assert "0,00" not in ekran._kafel_poczatkowy.text()
    assert "—" in ekran._kafel_koncowy.text()
    assert "0,00" not in ekran._kafel_koncowy.text()
    assert ekran._panel_informacje.text() == ekran_remanenty._ZACHETA_PANELU


def test_stan3_brak_remanentu_koncowego_gdy_poczatkowy_jest(
    qtbot, tmp_path, pomost_zadan
):
    """Stan 3, wariant drugi. Remanent o wartości ZERO jest dopuszczalny
    i tu właśnie taki jest wpisany jako początkowy — kafel ma pokazać
    `0,00 zł`, a nie `—`.

    MUTACJA-DOWOD: sprowadzenie warunku w `_zdanie_stanu_pustego`
    do „nie ma żadnego wiersza" (zamiast osobnego sprawdzenia obu typów)
    daje tu puste zdanie, mimo że remanentu końcowego nadal nie ma i rok
    nadal się nie zamknie. Druga mutacja: kafel odczytujący brak spisu z
    wartości `0,00` zamiast z pustego napisu adaptera zamieniłby ten
    zerowy remanent w `—`."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _wstaw_remanent(
            conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="0.00"
        ),
    )
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        assert ekran._tabela.rowCount() == 1
        assert ekran._stos.currentWidget() is ekran._tabela, (
            "Remanent początkowy istnieje — tabela ma jeden PRAWDZIWY wiersz do "
            "pokazania, więc nie wolno jej zastępować PustyStan."
        )
        assert ekran._komunikat.text() == "Brak remanentu końcowego (spis na 31.12)."
        assert "0,00 zł" in ekran._kafel_poczatkowy.text()
        assert "—" in ekran._kafel_koncowy.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- stan 5: błąd odczytu ----------------------------------------------


def test_stan5_blad_po_udanym_pokazie_nie_zostawia_widoku_sprzed_bledu(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 5 ekranu: po nieudanym DRUGIM „Pokaż" kafle i wiersze z
    pierwszego, udanego biegu nie mogą zostać na ekranie — właściciel nie
    ma jak poznać, że „45000,00 zł" jest sprzed błędu.

    Zlecenie idzie tu bez `_pokaz` (ten czyści stan przed wysłaniem), więc
    stan sprzed błędu zdejmuje tylko `_blad`. Zasłona jest pokazana jak w
    `_pokaz`, żeby było widać, czy `_blad` ją zdejmuje.

    MUTACJA-DOWOD: usunięcie z `_blad` czyszczenia stanu (linie
    `self._dane = None`, `setRowCount(0)`, oba `_tekst_kafla("", 0)`)
    zostawia widoczne 45000,00 zł i jeden wiersz tabeli. Usunięcie
    `self._ustaw_zajety(False)` z `_blad` zostawia zasłonę i wyłączone
    „Pokaż". Asercje niżej sprawdzają OBIE rzeczy naraz: że stanu sprzed
    błędu nie ma i że na jego miejscu stoi zdanie nazywające błąd (samo
    wyczyszczenie czytałoby się jak stan 3, czyli „brak remanentu")."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _wstaw_remanent(
            conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="45000.00"
        ),
    )
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert "45000,00 zł" in ekran._kafel_poczatkowy.text()
        assert ekran._tabela.rowCount() == 1

        def _wybuchnij(cfg, conn, rok, *, kontekst):
            raise RuntimeError("baza zwróciła błąd")

        monkeypatch.setattr(polecenia, "pobierz_remanenty_roku", _wybuchnij)

        ekran._ustaw_zajety(True)
        ekran._kontekst.wyslij(
            ekran._watek, ekran_remanenty._POL_LISTA, polecenia.pobierz_remanenty_roku, ekran._rok()
        )
        qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

        assert ekran._dane is None
        assert ekran._tabela.rowCount() == 0
        assert "45000,00 zł" not in ekran._kafel_poczatkowy.text()
        assert ekran._komunikat.text() == "Nie udało się wczytać remanentów."
        assert ekran._stos.currentWidget() is ekran._tabela, (
            "Błąd odczytu nie jest jedną z czterech sytuacji z "
            "wytyczne interfejsu — bez bitmapy PustyStan."
        )
        assert ekran._panel_informacje.text() == ekran_remanenty._ZACHETA_PANELU
        assert not ekran._przycisk_nowy_poczatkowy.isEnabled()
        assert not ekran._przycisk_eksportuj.isEnabled()
        assert ekran._przycisk_pokaz.isEnabled(), "Po błędzie „Pokaż” ma być znów dostępny, zasłona zdjęta."
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- stan 7: blokada regulaminowa --------------------------------------


def test_stan7_blokada_pozycji_nr_1_gasi_przycisk_z_podanym_powodem(
    qtbot, tmp_path, pomost_zadan
):
    """Stan 7: w księdze roku są już wpisy, więc remanent początkowy nie
    może być pozycją nr 1 — `kpir.model.zapisz_remanent_poczatkowy`
    odmówiłby po kliknięciu. Ekran mówi to PRZED kliknięciem, i to
    zdaniem widocznym na ekranie, nie samym wyszarzeniem.

    MUTACJA-DOWOD: usunięcie `self._etykieta_blokad.setText`
    z `_ustaw_stan_przyciskow` (albo przeniesienie powodu wyłącznie do
    `setToolTip`) zostawia właściciela z martwym przyciskiem bez
    wyjaśnienia — asercja na `_etykieta_blokad` to łapie osobno od
    asercji na `toolTip`. Remanent KOŃCOWY ma tu zostać włączony: ta
    blokada dotyczy wyłącznie początkowego."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _wstaw_wpis_kpir)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        assert not ekran._przycisk_nowy_poczatkowy.isEnabled()
        powod = "musi być pozycją nr 1 księgi roku 2026"
        assert powod in ekran._przycisk_nowy_poczatkowy.toolTip()
        assert powod in ekran._etykieta_blokad.text()
        assert ekran._przycisk_nowy_koncowy.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- stan 8: okres zamknięty -------------------------------------------


def test_stan8_rok_zamkniety_gasi_oba_przyciski_a_tabela_zostaje_czytelna(
    qtbot, tmp_path, pomost_zadan
):
    """Stan 8: rok zamknięty ⇒ oba warianty `+ Nowy remanent` wyłączone
    („zmiana remanentu wymaga storna, nie edycji"), ale tabela i panel
    pozostają czytelne — rok zamknięty to nie jest brak danych.

    MUTACJA-DOWOD: zgaszenie przy `rok_zamkniety` tylko JEDNEGO
    przycisku (np. pominięcie `blokada_koncowy` w `_ustaw_stan_
    przyciskow`) przepuściłoby wpis remanentu końcowego do zamkniętego
    roku. Druga mutacja: wyczyszczenie tabeli przy zamkniętym roku —
    asercja `rowCount == 2` broni czytelności."""

    def _przygotuj(conn: sqlite3.Connection) -> None:
        _wstaw_remanent(conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="45000.00")
        _wstaw_remanent(conn, typ="koncowy", data=f"{ROK}-12-31", wartosc="41250.00")
        _zamknij_rok(conn)

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        assert not ekran._przycisk_nowy_poczatkowy.isEnabled()
        assert not ekran._przycisk_nowy_koncowy.isEnabled()
        assert "wymaga storna" in ekran._przycisk_nowy_poczatkowy.toolTip()
        assert "wymaga storna" in ekran._przycisk_nowy_koncowy.toolTip()
        assert "wymaga storna" in ekran._etykieta_blokad.text()
        assert ekran._tabela.rowCount() == 2
        assert ekran._przycisk_eksportuj.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- panel prawy -------------------------------------------------------


def test_wybor_wiersza_laduje_pozycje_remanentu_do_panelu(
    qtbot, tmp_path, pomost_zadan
):
    """Panel prawy — sekcja „Informacje" i tabela „Pozycje
    remanentu", ładowana OSOBNYM zleceniem (`remanenty_pozycje`).

    MUTACJA-DOWOD: usunięcie `self._kontekst.wyslij(... _POL_
    POZYCJE ...)` z `_wiersz_wybrany` zostawia tabelę pozycji pustą, a
    `pomost_zadan.czekaj_na(... _POL_POZYCJE)` kończy się realnym `TimeoutError`,
    nie przechodzi po cichu. Druga mutacja: wypełnienie panelu wierszem
    o stałym indeksie zamiast zaznaczonym — test zaznacza wiersz DRUGI
    (remanent końcowy), nie pierwszy."""

    def _przygotuj(conn: sqlite3.Connection) -> None:
        id_p = _wstaw_remanent(
            conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="10.00"
        )
        _wstaw_pozycje(conn, id_p, lp=1, nazwa="Papier ksero A4 80g")
        id_k = _wstaw_remanent(
            conn, typ="koncowy", data=f"{ROK}-12-31", wartosc="30.00"
        )
        for lp, nazwa in enumerate(("Toner HP 305A", "Segregator A4/75", "Teczka"), 1):
            _wstaw_pozycje(conn, id_k, lp=lp, nazwa=nazwa)

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._tabela.rowCount() == 2

        with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_POZYCJE):
            ekran._tabela.selectRow(1)

        assert ekran._tabela_pozycji.rowCount() == 3
        assert ekran._tabela_pozycji.item(0, 1).text() == "Toner HP 305A"
        opis = ekran._panel_informacje.text()
        assert "Końcowy" in opis
        assert f"{ROK}-12-31" in opis
        assert "Liczba pozycji: 3" in opis
        assert "30,00 zł" in opis
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- eksport -----------------------------------------------------------


def test_eksportuj_tworzy_plik(qtbot, tmp_path, pomost_zadan):
    """Przycisk `Eksportuj`. Nic nie mutuje w bazie —
    dowodem jest istnienie PLIKU, nie wpis w dzienniku.

    MUTACJA-DOWOD: podmiana `polecenia.eksportuj_remanenty` na
    wywołanie, które tylko zwraca ścieżkę bez zapisu (albo usunięcie
    `_POL_EKSPORT` z `_wynik_gotowy`, przez co zlecenie nigdy nie
    wraca), przewraca ten test — asercja czyta dysk, nie widżet."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _wstaw_remanent(
            conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="45000.00"
        ),
    )
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._przycisk_eksportuj.isEnabled()

        with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_EKSPORT):
            ekran._eksportuj()

        plik = tmp_path / "eksport" / "remanenty.csv"
        assert plik.exists()
        assert "poczatkowy" in plik.read_text(encoding="utf-8")
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- przełączenie podmiotu ---------------------------------------------


def test_podmiot_zmieniony_czysci_widok(qtbot, tmp_path, pomost_zadan):
    """MUTACJA-DOWOD: usunięcie `self._wyczysc_widok` z
    `_podmiot_zmieniony` zostawia kafle i wiersze POPRZEDNIEGO podmiotu
    pod nazwą nowego — remanent jest wielkością podmiotu, więc byłaby to
    po prostu nieprawda o cudzej księdze."""
    cfg, watek, _ = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _wstaw_remanent(
            conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="45000.00"
        ),
    )
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._tabela.rowCount() == 1

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._dane is None
        assert ekran._tabela.rowCount() == 0
        assert ekran._tabela_pozycji.rowCount() == 0
        assert ekran._komunikat.text() == ""
        assert ekran._etykieta_blokad.text() == ""
        assert ekran._stos.currentWidget() is ekran._tabela, (
            "Przełączenie podmiotu nie jest POTWIERDZENIEM braku remanentów."
        )
        assert "45000,00 zł" not in ekran._kafel_poczatkowy.text()
        assert ekran._panel_informacje.text() == ekran_remanenty._ZACHETA_PANELU
        assert not ekran._przycisk_nowy_poczatkowy.isEnabled()
        assert not ekran._przycisk_nowy_koncowy.isEnabled()
        assert not ekran._przycisk_eksportuj.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- ciągłość remanentów po zapisie -------------------------------------


def test_niezgodny_remanent_poczatkowy_ostrzega_obiema_kwotami(qtbot, watek_gotowy, monkeypatch):
    """Koniec 2025 to remanent 45 000,00 zł, a początkowy 2026 wpisany na 4 500,00 zł. Różnica to
    4 500,00 − 45 000,00 = −40 500,00 zł (dochód roczny zależy od tej różnicy, art. 24 ust. 2 ustawy o PIT).
    Okno ma to pokazać po zapisie tym samym tekstem co wiersz poleceń, a nie tylko napisać „zapisany”.

    MUTACJA-DOWOD: usunięcie wywołania `_ostrzez_o_niezgodnosci` po zapisie — ostrzeżenie nie pada.
    """
    cfg, watek, _ = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(
        ekran_remanenty.QMessageBox,
        "warning",
        lambda *args: ostrzezenia.append(args),
    )
    ciaglosc = kpir_model.CiaglaoscRemanentow(
        stan="niezgodne",
        rok=ROK,
        rok_poprzedni=ROK - 1,
        remanent_poczatkowy=Decimal("4500.00"),
        remanent_koncowy_poprzedni=Decimal("45000.00"),
        roznica=Decimal("-40500.00"),
    )

    ekran._ostrzez_o_niezgodnosci(ciaglosc)

    assert len(ostrzezenia) == 1
    tekst = ostrzezenia[0][2]
    assert "4500.00" in tekst and "45000.00" in tekst and "-40500.00" in tekst, tekst
    assert "NIE zgadza się" in tekst


def test_zgodny_remanent_nie_ostrzega(qtbot, watek_gotowy, monkeypatch):
    cfg, watek, _ = watek_gotowy
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(ekran_remanenty.QMessageBox, "warning", lambda *args: ostrzezenia.append(args))
    ciaglosc = kpir_model.CiaglaoscRemanentow(
        stan="zgodne",
        rok=ROK,
        rok_poprzedni=ROK - 1,
        remanent_poczatkowy=Decimal("45000.00"),
        remanent_koncowy_poprzedni=Decimal("45000.00"),
        roznica=Decimal("0.00"),
    )

    ekran._ostrzez_o_niezgodnosci(ciaglosc)

    assert ostrzezenia == []


# --- rok ekranu z nagłówka programu ------------------------------------


def test_rok_ekranu_idzie_z_naglowka_nie_z_zegara(qtbot, watek_gotowy):
    """Nagłówek programu na 2025, a zegar w chwili budowy okna może być inny. Ekran ma pokazać rok z nagłówka
    (`ustaw_rok`), a pole nie może być zmienione ręcznie, bo wtedy ekran pokazałby inny rok niż reszta okna.
    Ręcznie: nagłówek 2025 daje `_rok() == 2025`; sam zegar dawałby rok bieżący, czyli inny.

    MUTACJA-DOWOD: `_pole_rok` z `date.today().year` bez `ustaw_rok` — rok ekranu zostaje z zegara.
    """
    cfg, watek, _ = watek_gotowy
    ekran = EkranRemanenty(cfg, watek)
    qtbot.addWidget(ekran)

    ekran.ustaw_rok(2025)
    assert ekran._rok() == 2025
    assert not ekran._pole_rok.isEnabled()

    ekran._ustaw_stan_przyciskow(False)
    assert not ekran._pole_rok.isEnabled(), "odblokowanie po odświeżeniu pozwoliłoby zmienić rok ręcznie"


# --- ścieżki zapisu z ekranu: druga brama i wysyłka -----------------------


def _uruchom_watek_z_poczatkowym(qtbot, pomost_zadan, tmp_path):
    return _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        przygotuj=lambda conn: _wstaw_remanent(conn, typ="poczatkowy", data=f"{ROK}-01-01", wartosc="45000.00"),
    )


def _przechwyc_wysylke(monkeypatch, ekran) -> list[tuple]:
    """Zapisy idą przez `_kontekst.wyslij`; test czyta, co by poszło do wątku, bez czekania na bazę."""
    wyslane: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *args, **kwargs: wyslane.append(args))
    return wyslane


def test_zapis_koncowego_wysyla_date_31_12_roku_ekranu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Spis pusty na 31.12.2026: po obu bramach zapis idzie z rokiem ekranu i datą 31.12 tego roku.
    Ręcznie: spis pusty to wartość 0,00 zł. Zapisany remanent końcowy ma datę 2026-12-31, nie inną.

    MUTACJA-DOWOD: podmiana `date(dane.rok, 12, 31)` na `date.today()` w `_nowy_remanent_koncowy`.
    """
    cfg, watek, _ = _uruchom_watek_z_poczatkowym(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._przycisk_nowy_koncowy.isEnabled()

        def formularz_spis_pusty(self):
            self._pole_spis_pusty.setChecked(True)
            self._sprobuj_zatwierdzic()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_zamkniecia._RemanentKoncowyDialog, "exec", formularz_spis_pusty)
        monkeypatch.setattr(
            ekran_zamkniecia._PotwierdzRemanentDialog, "exec", lambda self: QDialog.DialogCode.Accepted
        )
        wyslane = _przechwyc_wysylke(monkeypatch, ekran)

        ekran._przycisk_nowy_koncowy.click()

        assert len(wyslane) == 1
        _watek, id_polecenia, funkcja, rok, data_spisu, wartosc = wyslane[0]
        assert id_polecenia == ekran_remanenty._POL_ZAPISZ_KONCOWY
        assert funkcja is polecenia.zapisz_remanent_koncowy
        assert (rok, data_spisu) == (ROK, date(ROK, 12, 31))
        assert wartosc == Decimal("0")
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zapis_poczatkowego_wysyla_date_spisu_z_formularza(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Spis początkowy na 31.12.2025 dla roku 2026 (§ 20 ust. 2 rozporządzenia): data z formularza, nie z
    dzisiaj i nie 1.01. Rok to rok ekranu, 2026."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._przycisk_nowy_poczatkowy.isEnabled()

        def formularz_z_data_spisu(self):
            self._data_spisu.setDate(QDate(ROK - 1, 12, 31))
            self._pole_spis_pusty.setChecked(True)
            self._sprobuj_zatwierdzic()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_zamkniecia._RemanentPoczatkowyDialog, "exec", formularz_z_data_spisu)
        monkeypatch.setattr(
            ekran_zamkniecia._PotwierdzRemanentDialog, "exec", lambda self: QDialog.DialogCode.Accepted
        )
        wyslane = _przechwyc_wysylke(monkeypatch, ekran)

        ekran._przycisk_nowy_poczatkowy.click()

        assert len(wyslane) == 1
        _watek, id_polecenia, funkcja, rok, data_spisu, wartosc = wyslane[0]
        assert id_polecenia == ekran_remanenty._POL_ZAPISZ_POCZATKOWY
        assert funkcja is polecenia.zapisz_remanent_poczatkowy
        assert (rok, data_spisu) == (ROK, date(ROK - 1, 12, 31))
        assert wartosc == Decimal("0")
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowana_druga_brama_nie_wysyla_zapisu(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """„Anuluj” w potwierdzeniu remanentu końcowego nie może nic zapisać: zapis nieodwracalny idzie
    tylko po drugiej bramie.

    MUTACJA-DOWOD: usunięcie `if potwierdzenie.exec() != ...: return` w `_nowy_remanent_koncowy`.
    """
    cfg, watek, _ = _uruchom_watek_z_poczatkowym(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        def formularz_spis_pusty(self):
            self._pole_spis_pusty.setChecked(True)
            self._sprobuj_zatwierdzic()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_zamkniecia._RemanentKoncowyDialog, "exec", formularz_spis_pusty)
        monkeypatch.setattr(
            ekran_zamkniecia._PotwierdzRemanentDialog, "exec", lambda self: QDialog.DialogCode.Rejected
        )
        wyslane = _przechwyc_wysylke(monkeypatch, ekran)

        ekran._przycisk_nowy_koncowy.click()

        assert wyslane == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowany_formularz_nie_otwiera_drugiej_bramy(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """„Anuluj” w samym formularzu remanentu początkowego kończy przebieg: potwierdzenie się nie otwiera
    i nic nie idzie do wątku."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        potwierdzenia: list[object] = []
        monkeypatch.setattr(
            ekran_zamkniecia._RemanentPoczatkowyDialog,
            "exec",
            lambda self: QDialog.DialogCode.Rejected,
        )
        monkeypatch.setattr(
            ekran_zamkniecia._PotwierdzRemanentDialog,
            "exec",
            lambda self: potwierdzenia.append(self) or QDialog.DialogCode.Accepted,
        )
        wyslane = _przechwyc_wysylke(monkeypatch, ekran)

        ekran._przycisk_nowy_poczatkowy.click()

        assert potwierdzenia == []
        assert wyslane == []
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- zatwierdzony zapis z ekranu: skutek w bazie (bez przechwytywania wysyłki) ---


def _pozycja_testowa() -> kpir_model.PozycjaRemanentu:
    """Ręcznie: 2 szt. po 10,00 zł to 20,00 zł wartości spisu."""
    return kpir_model.PozycjaRemanentu(
        nazwa="Towar testowy",
        ilosc=Decimal("2"),
        jm="szt.",
        cena_jednostkowa=Decimal("10.00"),
        zbior="remanent",
        stawka_vat=None,
    )


def _asercje_zapisu_remanentu(sciezka_bazy, *, typ: str, data: str) -> None:
    """Świeży odczyt bazy po zdarzeniu: jeden remanent danego typu z datą, wartością 20,00 zł
    i jedną pozycją (nazwa, ilość, cena, wartość) równą wpisanej w formularzu."""
    conn = db.polacz(sciezka_bazy)
    try:
        wiersze = conn.execute(
            "SELECT id, data, wartosc FROM remanent WHERE rok = ? AND typ = ?", (ROK, typ)
        ).fetchall()
        assert len(wiersze) == 1, wiersze
        remanent_id, zapisana_data, wartosc = wiersze[0]
        assert zapisana_data == data
        assert Decimal(wartosc) == Decimal("20")
        pozycje = conn.execute(
            "SELECT nazwa, ilosc, cena_jednostkowa, wartosc FROM pozycja_remanentu WHERE remanent_id = ?",
            (remanent_id,),
        ).fetchall()
        assert [
            (nazwa, Decimal(ilosc), Decimal(cena), Decimal(wart)) for nazwa, ilosc, cena, wart in pozycje
        ] == [("Towar testowy", Decimal("2"), Decimal("10"), Decimal("20"))]
    finally:
        conn.close()


def test_zatwierdzony_zapis_poczatkowego_trafia_do_bazy_z_data_i_pozycja(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Zatwierdzony remanent początkowy na 31.12.2025 (dla roku 2026) z jedną pozycją 2 szt. × 10,00 zł
    ma w bazie remanent typu poczatkowy z datą 2025-12-31 i wartością 20,00 zł oraz tę pozycję.

    MUTACJA-DOWOD: usunięcie `pozycje=pozycje` przy wysyłce w `_nowy_remanent_poczatkowy` (zapis bez pozycji).
    """
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._przycisk_nowy_poczatkowy.isEnabled()

        def formularz_z_pozycja(self):
            self._data_spisu.setDate(QDate(ROK - 1, 12, 31))
            self._pozycje_wynik = [_pozycja_testowa()]
            # Zatwierdzenie ustawia też wartość spisu, jak `_sprobuj_zatwierdzic`: 2 szt. × 10,00 zł.
            self._wartosc_wynik = Decimal("20.00")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_zamkniecia._RemanentPoczatkowyDialog, "exec", formularz_z_pozycja)
        monkeypatch.setattr(
            ekran_zamkniecia._PotwierdzRemanentDialog, "exec", lambda self: QDialog.DialogCode.Accepted
        )

        with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_ZAPISZ_POCZATKOWY):
            ekran._przycisk_nowy_poczatkowy.click()

        _asercje_zapisu_remanentu(sciezka_bazy, typ="poczatkowy", data="2025-12-31")
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zatwierdzony_zapis_koncowego_trafia_do_bazy_z_data_31_12_i_pozycja(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Zatwierdzony remanent końcowy z jedną pozycją 2 szt. × 10,00 zł na 31.12 roku ekranu ma w bazie
    remanent typu koncowy z datą 2026-12-31 i wartością 20,00 zł oraz tę pozycję. Remanent początkowy
    z setupu (45 000,00 zł) zostaje nietknięty.

    MUTACJA-DOWOD: usunięcie `pozycje=pozycje` przy wysyłce w `_nowy_remanent_koncowy` (zapis bez pozycji).
    """
    cfg, watek, sciezka_bazy = _uruchom_watek_z_poczatkowym(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = _zbuduj_ekran(qtbot, cfg, watek)
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._przycisk_nowy_koncowy.isEnabled()

        def formularz_z_pozycja(self):
            self._pozycje_wynik = [_pozycja_testowa()]
            # Zatwierdzenie ustawia też wartość spisu, jak `_sprobuj_zatwierdzic`: 2 szt. × 10,00 zł.
            self._wartosc_wynik = Decimal("20.00")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_zamkniecia._RemanentKoncowyDialog, "exec", formularz_z_pozycja)
        monkeypatch.setattr(
            ekran_zamkniecia._PotwierdzRemanentDialog, "exec", lambda self: QDialog.DialogCode.Accepted
        )

        with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_ZAPISZ_KONCOWY):
            ekran._przycisk_nowy_koncowy.click()

        _asercje_zapisu_remanentu(sciezka_bazy, typ="koncowy", data=f"{ROK}-12-31")
    finally:
        watek.zatrzymaj()
        watek.wait()


def _ekran_z_remanentem_miesiecznym(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch):
    """Ekran z jednym remanentem miesięcznym na czerwiec 2026, zapisanym przez okno (ta sama usługa co CLI)."""

    def przygotuj(conn):
        _wstaw_remanent(conn, typ="poczatkowy", data="2025-12-31", wartosc="0")

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    zamknij_watek.append(watek)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(
        ekran_remanenty.QMessageBox, "question",
        lambda *a, **k: ekran_remanenty.QMessageBox.StandardButton.Yes,
    )
    ekran._pole_miesiac.setText("2026-06")
    ekran._pole_wartosc_miesieczna.setText("50000")
    with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_ZAPISZ_MIESIECZNY):
        ekran._zapisz_miesieczny()
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
    assert ekran._wybor_miesieczny.count() == 1
    return ekran


def test_ponowne_wczytanie_czysci_liste_remanentow_miesiecznych(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Lista remanentów miesięcznych nie zostaje z poprzedniego odczytu, gdy ekran wczytuje rok od nowa: wybór
    wycofania nie może wskazywać pozycji, której odpowiedź jeszcze nie potwierdziła.

    MUTACJA-DOWÓD: usunięcie `self._wybor_miesieczny.clear()` z `_pokaz` zostawia pozycję i asercja w bloku
    czekania czerwieni się."""
    ekran = _ekran_z_remanentem_miesiecznym(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch)

    with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_LISTA):
        ekran._pokaz()
        assert ekran._wybor_miesieczny.count() == 0

    assert ekran._wybor_miesieczny.count() == 1


def test_blad_wczytania_czysci_liste_remanentow_miesiecznych(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch, zapadka_okien_bledu
):
    """Po błędzie odczytu lista remanentów miesięcznych jest pusta, a przycisk wycofania wyłączony: pozycja z udanego
    odczytu nie może wyglądać jak odpowiedź na bieżące żądanie.

    MUTACJA-DOWÓD: usunięcie czyszczenia w gałęzi `_POL_LISTA` w `_blad` zostawia pozycję i asercja czerwieni się."""
    ekran = _ekran_z_remanentem_miesiecznym(qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch)

    def _wybuchnij(*_a, **_k):
        raise RuntimeError("baza zwróciła błąd")

    monkeypatch.setattr(polecenia, "pobierz_remanenty_roku", _wybuchnij)
    ekran.odswiez()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    assert ekran._wybor_miesieczny.count() == 0
    assert not ekran._przycisk_wycofaj_miesieczny.isEnabled()


def test_okno_zapisuje_i_wycofuje_remanent_miesieczny_przez_usluge(
    qtbot, tmp_path, pomost_zadan, zamknij_watek, monkeypatch
):
    """Okno ma ten sam skutek co CLI i stronę: zapis remanentu na koniec czerwca zostawia wiersz, a wycofanie go
    usuwa i lista wyboru gaśnie. Potwierdzenie dialogu przepuszczone."""

    def przygotuj(conn):
        _wstaw_remanent(conn, typ="poczatkowy", data="2025-12-31", wartosc="0")

    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=przygotuj)
    zamknij_watek.append(watek)
    ekran = _zbuduj_ekran(qtbot, cfg, watek)
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
    monkeypatch.setattr(
        ekran_remanenty.QMessageBox, "question",
        lambda *a, **k: ekran_remanenty.QMessageBox.StandardButton.Yes,
    )

    ekran._pole_miesiac.setText("2026-06")
    ekran._pole_wartosc_miesieczna.setText("50000")
    with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_ZAPISZ_MIESIECZNY):
        ekran._zapisz_miesieczny()
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
    assert ekran._wybor_miesieczny.count() == 1
    assert ekran._wybor_miesieczny.itemText(0).startswith("2026-06: ")
    assert ekran._wybor_miesieczny.itemText(0).endswith(" zł")
    assert ekran._przycisk_wycofaj_miesieczny.isEnabled()

    with pomost_zadan.czekaj_na(qtbot, ekran_remanenty._POL_WYCOFAJ_MIESIECZNY):
        ekran._wycofaj_miesieczny()
    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
    assert ekran._wybor_miesieczny.count() == 0
    conn = db.polacz(sciezka_bazy)
    try:
        assert conn.execute("SELECT count(*) FROM remanent_miesieczny").fetchone()[0] == 0
        assert conn.execute(
            "SELECT count(*) FROM dziennik_zdarzen WHERE operacja = 'remanent_miesieczny_wycofanie'"
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_remanent_koncowy_przed_31_12_ma_w_ekranie_powod_blokady(tmp_path, monkeypatch) -> None:
    """Dziś 23.12.2026: remanent końcowy na 31.12.2026 jeszcze nie da się zapisać. Ekran dostaje powód z tej samej
    funkcji co domena (`uslugi.kpir.blokada_remanentu_koncowego`), więc przycisk gaśnie przed kliknięciem. Dziś
    blokada jest pusta: gałąź „brak końcowego” liczy odmowę z przepisu i nie sprawdza daty."""
    from datetime import date

    from eliczydlo.core import config as core_config
    from eliczydlo.core import db
    from eliczydlo.klienci import polecenia
    from eliczydlo.uslugi import kpir as uslugi_kpir
    from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(2026, 12, 23))
    cfg = core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {"data_rozpoczecia": date(2020, 1, 1), "status_vat": "niezarejestrowany"},
            "sciezki": {"eksport": "dane/eksport"},
        },
    )
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        remanenty = polecenia.pobierz_remanenty_roku(cfg, conn, 2026, kontekst=kontekst_testowy("test"))
    finally:
        conn.close()
    assert "dopiero po tym dniu" in remanenty.blokada_koncowy


def test_zakonczona_dzialalnosc_daje_odmowe_zakonczenia_a_nie_obietnice_po_dniu(tmp_path, monkeypatch) -> None:
    """Działalność zakończyła się 30.06.2026, dziś 23.12.2026. Remanent końcowy na 31.12.2026 nigdy się nie zapisze,
    więc blokada mówi o zakończeniu i wskazuje spis z natury, a nie że zapisze się „dopiero po tym dniu”. Najpierw
    liczy się odmowa zakończenia, potem warunek daty. Na starym kodzie blokada wygląda na czekanie do 31.12 i pada asercja."""
    from datetime import date

    from eliczydlo.core import config as core_config
    from eliczydlo.core import db
    from eliczydlo.uslugi import kpir as uslugi_kpir
    from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

    monkeypatch.setattr(uslugi_kpir, "_dzis", lambda: date(2026, 12, 23))
    cfg = core_config.Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "dzialalnosc": {
                "data_rozpoczecia": date(2020, 1, 1),
                "data_zakonczenia": date(2026, 6, 30),
                "status_vat": "niezarejestrowany",
            },
            "sciezki": {"eksport": "dane/eksport"},
        },
    )
    conn = db.polacz(tmp_path / "test.db")
    db.migruj(conn)
    oznacz_podmiot(conn)
    try:
        blokada = uslugi_kpir.blokada_remanentu_koncowego(cfg, conn, 2026)
    finally:
        conn.close()

    assert "dzialalnosc spis" in blokada
    assert "dopiero po tym dniu" not in blokada
