"""Ekran „Podatki i deklaracje > Rozliczenie roczne” —
.

Pełny ekran przez wątek roboczy, wzorem `test_gui_kontrola_miesiaca.py`
i `test_gui_zamkniecia.py`. Warstwa usług ma własny plik bez Qt
(`test_uslugi_rozliczenie_roczne.py`) — tutaj sprawdzane jest wyłącznie
to, co robi OKNO: które stany kontraktu naprawdę mają nośnik na
ekranie, czy bramka jest wyłączona z powodem, czy potwierdzenie
zamknięcia roku jest nie do obejścia i czy po mutacji ekran sam się
odświeża.

## Dlaczego rok testowy jest ROKIEM MINIONYM

`gui.polecenia.pobierz_dane_rozliczenia_rocznego` liczy `dzis` jako
`date.today` — fakt czasu wykonania, nie dana z formularza, więc test
nie ma jak go podstawić przez sam ekran. Rok jeszcze trwający zawsze
daje bramę „rok jeszcze trwa”, czyli przycisk `Przygotuj rozliczenie
roczne` wyłączony NIEZALEŻNIE od stanu księgi — a wtedy testy
potwierdzenia zamknięcia roku sprawdzałyby wyłącznie to, że wyłączony
przycisk nic nie robi. Stąd `ROK = 2025` i jawna asercja
`_wymagaj_ze_rok_minal` w każdym teście, który na tym polega: gdyby
ktoś uruchomił bramkę na maszynie z cofniętym zegarem, ma dostać jedno
czytelne zdanie, a nie sześć niezrozumiałych czerwonych testów.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QPushButton

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import rozliczenie_roczne as ekran_modul
from eliczydlo.gui.screens.rozliczenie_roczne import EkranRozliczenieRoczne
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.uslugi import dokumenty as uslugi_dokumenty
from eliczydlo.uslugi import podatki as uslugi_podatki
from eliczydlo.podatki import straty
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, zasiej_zbieg_tytulow

#: Rok MINIONY — patrz docstring modułu.
ROK = 2025

def _wymagaj_ze_rok_minal() -> None:
    assert date.today() > date(ROK, 12, 31), (
        f"Ten test zakłada, że rok {ROK} już minął — inaczej brama "
        "„rok jeszcze trwa” wyłącza przycisk niezależnie od stanu księgi "
        "i test przestaje sprawdzać to, co miał sprawdzać. Podbij stałą "
        "`ROK` albo sprawdź zegar maszyny."
    )

def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(ROK, 1, 1)},
            "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )

def _wpis_kosztowy(conn: sqlite3.Connection, *, miesiac: str) -> None:
    """Jeden wpis KPIR jako dowód wewnętrzny — wzorem
    `test_gui_zamkniecia.py::_wpis_kosztowy`. `lp` liczone dynamicznie,
    bo Lp. 1 zajmuje wpis remanentu początkowego."""
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (ROK,)
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO kpir_wpis (
            rok, lp, miesiac, data_zdarzenia, kol4_nr_dowodu, kol6_nazwa,
            kol7_adres, kol8_opis, kol9_wartosc_sprzedanych_towarow,
            kol10_pozostale_przychody, kol11_razem_przychod,
            kol12_zakup_towarow, kol13_koszty_uboczne_zakupu,
            kol14_wynagrodzenia, kol15_pozostale_wydatki,
            kol16_razem_wydatki, kol17_wolna, kol18_koszty_br, kol19_uwagi,
            zrodlo_typ, miesiac_zamkniety
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1',
                  'wpis testowy', 0, 0, 0, 100, 0, 0, 0, 100, 0, 0, '',
                  'dowod_wewnetrzny', 0)
        """,
        (ROK, nastepny_lp, miesiac, f"{miesiac}-15"),
    )
    conn.commit()

def _rok_z_wpisami_bez_domkniecia(conn: sqlite3.Connection) -> None:
    """Stan 7 ekranu: księga ma treść, ale grudzień jest otwarty i nie
    ma remanentu końcowego — brama odmawia z powodem."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis_kosztowy(conn, miesiac=f"{ROK}-01")

def _rok_gotowy_do_zamkniecia(conn: sqlite3.Connection) -> None:
    """Rok kompletny wg `waliduj_kompletnosc_roku` — wzorem
    `test_gui_zamkniecia.py::_rok_gotowy_do_zamkniecia`."""
    _rok_z_wpisami_bez_domkniecia(conn)
    for numer_miesiaca in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer_miesiaca:02d}")
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0")
    )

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
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    yield cfg, watek, sciezka_bazy
    watek.zatrzymaj()
    watek.wait()

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

def _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran, rok: int = ROK) -> None:
    ekran._pole_rok.setText(str(rok))
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DANE):
        ekran._pokaz()

def _z_dysku(sciezka_bazy, odczyt):
    """Odczyt stanu bazy ŚWIEŻYM, krótkotrwałym połączeniem — nigdy przez
    `watek.conn`, który jest wyłączną własnością wątku roboczego (wzorzec
    z `test_gui_faktury_sprzedaz.py::_z_dysku`)."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()

def _statusy(ekran: EkranRozliczenieRoczne) -> list[str]:
    return [
        ekran._tabela_pozycji.item(wiersz, 2).text()
        for wiersz in range(ekran._tabela_pozycji.rowCount())
    ]

# --- stany 3, 4, 7 ----------------------------------------------------

def test_stan_3_rok_pusty_pokazuje_zdanie_i_zadnej_pozycji_gotowe(
    qtbot, watek_gotowy, pomost_zadan
):
    """Stan 3 ekranu: rok bez wpisów w księdze. Sześć pozycji jest
    widocznych, wszystkie „Wymaga uzupełnienia”, przycisk wyłączony."""
    _wymagaj_ze_rok_minal()
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

    assert ekran._dane is not None and ekran._dane.pusty is True
    assert "nie ma z czego powstać" in ekran._komunikat.text()
    # Sześć realnych wierszy checklisty — nie jest to wielka pusta
    # tabela, więc zostaje widoczna, bez `PustyStan` (patrz komentarz w
    # `rozliczenie_roczne.py::__init__` przy `_pusty_stan_pozycji`).
    assert ekran._stos_pozycji.currentWidget() is ekran._tabela_pozycji
    assert len(_statusy(ekran)) == len(
        uslugi_podatki.NAZWY_POZYCJI_LISTY_KONTROLNEJ
    )
    assert uslugi_podatki.STATUS_GOTOWE not in _statusy(ekran)
    assert not ekran._przycisk_przygotuj.isEnabled()

def test_ekran_ma_dokladnie_jeden_przycisk_glowny(qtbot, watek_gotowy, pomost_zadan):
    """dokładnie JEDEN przycisk na ekranie ma
    `rola="glowny"` — „Przygotuj rozliczenie roczne", cel ekranu."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

    glowne = [
        p for p in ekran.findChildren(QPushButton) if p.property("rola") == "glowny"
    ]
    assert len(glowne) == 1, (
        f"oczekiwano dokładnie 1 przycisku z rola=glowny, jest {len(glowne)}"
    )
    assert glowne[0] is ekran._przycisk_przygotuj

def test_stan_4_rok_przed_rozpoczeciem_dzialalnosci(qtbot, watek_gotowy, pomost_zadan):
    """Stan 4 ekranu — „pusty po filtrze”, inne zdanie niż stan 3."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran, rok=ROK - 1)

    assert ekran._dane is not None and ekran._dane.poza_zakresem is True
    assert ekran._stos_pozycji.currentWidget() is ekran._pusty_stan_pozycji
    assert "Działalność nie istniała" in ekran._pusty_stan_pozycji.naglowek()
    assert ekran._tabela_pozycji.rowCount() == 0
    assert not ekran._przycisk_przygotuj.isEnabled()
    assert not ekran._przycisk_zalacznik.isEnabled()

def test_stan_7_bramka_wylaczona_z_podanym_powodem_nigdy_ukryta(
    qtbot, tmp_path, pomost_zadan
):
    """MUTACJA-DOWOD: zastąpienie w `_ustaw_stan_przyciskow`
    warunku `not dane.brama` przez `setVisible(False)` (ukrycie zamiast
    wyłączenia) albo wyzerowanie `setToolTip` — kontrakt (stan 7) wymaga
    przycisku WYŁĄCZONEGO Z PODANYM POWODEM, „nigdy ukrytego”, a powód
    ma stać też w widocznym zdaniu przy przycisku, nie tylko w
    podpowiedzi wymagającej najechania myszą."""
    _wymagaj_ze_rok_minal()
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_z_wpisami_bez_domkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        assert ekran._dane is not None and ekran._dane.pusty is False
        assert not ekran._przycisk_przygotuj.isEnabled()
        assert ekran._przycisk_przygotuj.isVisible() or not ekran.isVisible()
        assert ekran._przycisk_przygotuj.isHidden() is False
        assert f"grudzień {ROK}" in ekran._brama.text()
        assert ekran._przycisk_przygotuj.toolTip() == ekran._brama.text()
        # Karta „Brakujące elementy” niesie obie drogi wyjścia z blokady.
        etykiety = [
            ekran._tabela_brakujacych.item(wiersz, 2).text()
            for wiersz in range(ekran._tabela_brakujacych.rowCount())
        ]
        assert "Dodaj remanent końcowy" in etykiety
        assert "Zamknięcia" in ekran._wskazowka_brakujacych.text()
    finally:
        watek.zatrzymaj()
        watek.wait()

# --- stan 5 -----------------------------------------------------------

def test_stan_5_blad_odczytu_kasuje_widok_sprzed_bledu(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """MUTACJA-DOWOD: usunięcie z gałęzi `_POL_DANE` w `_blad`
    wywołania `_wyczysc_widok` albo `_wypelnij_liste_kontrolna_statusem
    (_BRAK_WARTOSCI)` — na ekranie zostałaby wtedy lista sprzed błędu, z
    pozycjami niosącymi statusy z POPRZEDNIEGO, udanego biegu. Właściciel
    patrzący na taką listę nie ma jak odróżnić „sprawdzone i w porządku”
    od „nie sprawdzone, bo odczyt padł” — a kontrakt (stan 5) nazywa
    częściową listę NIEDOPUSZCZALNĄ wprost."""
    _wymagaj_ze_rok_minal()
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_z_wpisami_bez_domkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._dane is not None
        assert uslugi_podatki.STATUS_GOTOWE in _statusy(ekran)
        assert ekran._kafel_przychody.text() != "—"

        def _wybuchnij(cfg, conn, rok, *, kontekst):
            raise RuntimeError("baza zwróciła błąd")

        monkeypatch.setattr(
            polecenia, "pobierz_dane_rozliczenia_rocznego", _wybuchnij
        )

        ekran._pokaz()
        qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

        assert ekran._dane is None
        assert ekran._kafel_przychody.text() == "—"
        assert ekran._kafel_koszty.text() == "—"
        assert ekran._kafel_dochod.text() == "—"
        # Lista kontrolna WRACA do „—”: sześć nazw, zero statusów.
        assert _statusy(ekran) == ["—"] * len(
            uslugi_podatki.NAZWY_POZYCJI_LISTY_KONTROLNEJ
        )
        assert uslugi_podatki.STATUS_GOTOWE not in _statusy(ekran)
        assert ekran._tabela_zalacznikow.rowCount() == 0
        assert "Błąd odczytu" in ekran._komunikat.text()
        assert "nieznany" in ekran._komunikat.text()
        assert not ekran._przycisk_przygotuj.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()

# --- przełączenie podmiotu --------------------------------------------

def test_podmiot_zmieniony_czysci_widok(qtbot, tmp_path, pomost_zadan):
    _wymagaj_ze_rok_minal()
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_z_wpisami_bez_domkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._dane is not None

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._dane is None
        assert ekran._tabela_pozycji.rowCount() == 0
        # Przełączenie podmiotu to stan NEUTRALNY, nie potwierdzony pusty —
        # stos zostaje na tabeli, nigdy na `PustyStan`.
        assert ekran._stos_pozycji.currentWidget() is ekran._tabela_pozycji
        assert ekran._tabela_brakujacych.rowCount() == 0
        assert ekran._tabela_zalacznikow.rowCount() == 0
        assert ekran._kafel_dochod.text() == "—"
        assert ekran._brama.text() == ""
        assert ekran._komunikat.text() == ""
        assert not ekran._przycisk_przygotuj.isEnabled()
        assert not ekran._przycisk_zalacznik.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()

# --- potwierdzenie zamknięcia roku ------------------------------------

def _rok_zamkniety_w_bazie(sciezka_bazy) -> bool:
    return bool(
        _z_dysku(
            sciezka_bazy, lambda c: kpir_zamkniecie_roku.czy_rok_zamkniety(c, ROK)
        )
    )

def test_anulowanie_potwierdzenia_nie_zamyka_roku(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """MUTACJA-DOWOD: usunięcie z `_przygotuj_rozliczenie` bloku
    `if dialog.exec != QDialog.DialogCode.Accepted: return` (albo
    zamiana warunku na `== Rejected`) — rok zamykałby się na sam klik, bez
    zgody. Zamknięcie roku jest nieodwracalne: utrwala sumę kontrolną
    księgi i po nim żaden wpis nie da się zmienić inaczej niż stornem.

    Test celowo startuje z roku GOTOWEGO do zamknięcia — przycisk jest
    włączony, więc jedyną rzeczą, która tu powstrzymuje mutację, jest
    dialog potwierdzenia."""
    _wymagaj_ze_rok_minal()
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_do_zamkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert ekran._przycisk_przygotuj.isEnabled()
        assert ekran._brama.text() == ""

        wywolania_zamkniecia: list[int] = []
        oryginalne_zamknij = polecenia.zamknij_rok

        def _sledz_zamkniecie(cfg, conn, rok, *, kontekst):
            wywolania_zamkniecia.append(rok)
            return oryginalne_zamknij(cfg, conn, rok, kontekst=kontekst)

        monkeypatch.setattr(polecenia, "zamknij_rok", _sledz_zamkniecie)
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieRokuDialog,
            "exec",
            lambda self: QDialog.DialogCode.Rejected,
        )

        ekran._przycisk_przygotuj.click()
        qtbot.wait(200)

        assert wywolania_zamkniecia == []
        assert _rok_zamkniety_w_bazie(sciezka_bazy) is False
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_potwierdzone_zamkniecie_roku_mutuje_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """MUTACJA-DOWOD: usunięcie `self._odswiez_po_mutacji` z
    gałęzi `_POL_ZAMKNIJ_ROK` w `_wynik_gotowy` — baza byłaby zmieniona,
    ale ekran nadal pokazywałby stan sprzed zamknięcia (brak plakietki
    „Rok zamknięty”, przycisk wciąż włączony). Licznik wywołań adaptera
    `pobierz_dane_rozliczenia_rocznego` mierzy to wprost: bez odświeżenia
    zostaje na 1 i `waitUntil` kończy się realnym `TimeoutError`."""
    _wymagaj_ze_rok_minal()
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_do_zamkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        wywolania_danych: list[int] = []
        oryginalne_dane = polecenia.pobierz_dane_rozliczenia_rocznego

        def _sledz_dane(cfg, conn, rok, *, kontekst):
            wywolania_danych.append(rok)
            return oryginalne_dane(cfg, conn, rok, kontekst=kontekst)

        monkeypatch.setattr(
            polecenia, "pobierz_dane_rozliczenia_rocznego", _sledz_dane
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieRokuDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert wywolania_danych == [ROK]
        assert ekran._przycisk_przygotuj.isEnabled()

        ekran._przycisk_przygotuj.click()
        qtbot.waitUntil(lambda: _rok_zamkniety_w_bazie(sciezka_bazy), timeout=10000)
        qtbot.waitUntil(lambda: len(wywolania_danych) == 2, timeout=10000)

        # Stan 8 po odświeżeniu: plakietka z sumą kontrolną, przycisk
        # wyłączony, ale załączniki nadal wolno dodawać.
        qtbot.waitUntil(
            lambda: ekran._dane is not None and ekran._dane.rok_zamkniety,
            timeout=5000,
        )
        assert ekran._plakietka_zamkniecia.isHidden() is False
        assert "suma kontrolna" in ekran._plakietka_zamkniecia.text()
        assert ekran._dane is not None and ekran._dane.suma_kontrolna != ""
        assert not ekran._przycisk_przygotuj.isEnabled()
        assert ekran._przycisk_zalacznik.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_blad_eksportu_po_zamknieciu_roku_odswieza_ekran(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Zamknięcie roku zatwierdza się w transakcji, a eksport CSV biegnie PO niej.
    Błąd eksportu (pełny dysk) zostawia rok zamknięty w bazie. Bez odświeżenia
    w `_blad` ekran pokazywał stan sprzed zamknięcia: bez plakietki „Rok zamknięty”
    i z aktywnym „Przygotuj rozliczenie roczne”.

    MUTACJA-DOWOD: usunięcie gałęzi `_POL_ZAMKNIJ_ROK` w `_blad` (wywołania
    `_odswiez_po_mutacji`) — licznik `pobierz_dane_rozliczenia_rocznego` zostaje
    na 1, a czekanie na drugie czytanie kończy się `TimeoutError`.
    """
    from eliczydlo.uslugi import kpir as uslugi_kpir

    _wymagaj_ze_rok_minal()
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_do_zamkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        wywolania_danych: list[int] = []
        oryginalne_dane = polecenia.pobierz_dane_rozliczenia_rocznego

        def _sledz_dane(cfg, conn, rok, *, kontekst):
            wywolania_danych.append(rok)
            return oryginalne_dane(cfg, conn, rok, kontekst=kontekst)

        monkeypatch.setattr(
            polecenia, "pobierz_dane_rozliczenia_rocznego", _sledz_dane
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieRokuDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )

        def _pelny_dysk(cfg, conn, rok):
            raise OSError(28, "Brak miejsca na dysku")

        monkeypatch.setattr(uslugi_kpir, "eksportuj_po_zmianie", _pelny_dysk)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert wywolania_danych == [ROK]
        assert ekran._przycisk_przygotuj.isEnabled()

        ekran._przycisk_przygotuj.click()
        qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=10000)
        qtbot.waitUntil(lambda: len(wywolania_danych) == 2, timeout=10000)
        qtbot.waitUntil(
            lambda: ekran._dane is not None and ekran._dane.rok_zamkniety,
            timeout=5000,
        )

        # Rok jest zamknięty w bazie mimo błędu eksportu; ekran to pokazuje.
        assert _rok_zamkniety_w_bazie(sciezka_bazy) is True
        assert ekran._plakietka_zamkniecia.isHidden() is False
        assert not ekran._przycisk_przygotuj.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


# --- załączniki --------------------------------------------------------

def test_panel_zalacznikow_pokazuje_dokument_z_data_roku(
    qtbot, tmp_path, pomost_zadan
):
    """Panel jest podpięty pod `uslugi.dokumenty.zalaczniki_roku`:
    dokument z datą w roku pojawia się z nazwą, datą, formatem i
    rozmiarem; stan pusty ma własne zdanie."""
    _wymagaj_ze_rok_minal()
    plik = tmp_path / "zestawienie-kosztow.pdf"

    def _przygotuj(conn: sqlite3.Connection) -> None:
        _rok_z_wpisami_bez_domkniecia(conn)
        plik.write_bytes(b"z" * 2048)
        uslugi_dokumenty.zarejestruj_plik(
            conn,
            plik,
            rodzaj="inny",
            kontekst=kontekst_testowy(),
            data_dokumentu=f"{ROK}-07-31",
        )

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj)
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        assert ekran._tabela_zalacznikow.rowCount() == 1
        assert ekran._tabela_zalacznikow.item(0, 0).text() == plik.name
        assert ekran._tabela_zalacznikow.item(0, 1).text() == f"{ROK}-07-31"
        assert ekran._tabela_zalacznikow.item(0, 2).text() == "PDF"
        assert ekran._tabela_zalacznikow.item(0, 3).text() == "2 KB"
        assert ekran._pusty_zalaczniki.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()

def _liczba_dokumentow(sciezka_bazy) -> int:
    return int(
        _z_dysku(
            sciezka_bazy,
            lambda c: c.execute("SELECT COUNT(*) FROM dokument").fetchone()[0],
        )
    )

def test_dodanie_zalacznika_mutuje_baze_i_odswieza_ekran(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """MUTACJA-DOWOD: usunięcie `self._odswiez_po_mutacji` z
    gałęzi `_POL_ZALACZNIK` w `_wynik_gotowy` — plik wchodziłby do
    rejestru, a ekran zostawałby na danych sprzed rejestracji. Licznik
    wywołań adaptera `pobierz_dane_rozliczenia_rocznego` mierzy to
    wprost (wzorem `test_gui_kontrola_miesiaca
    .test_oznaczenie_kontroli_z_ekranu_mutuje_i_odswieza`): bez
    odświeżenia zostaje na 1 i `waitUntil` kończy się realnym
    `TimeoutError`, a nie cichym przejściem.

    Po rejestracji plik ma wiersz w panelu „Załączniki roczne” tego
    roku: załącznik dostaje datę dokumentu z pytania okna, a
    `uslugi.dokumenty.zalaczniki_roku` przypisuje dokumenty do roku wyłącznie po
    `data_dokumentu`. Bez daty panel zostawałby pusty, a ponowne dodanie
    kończyłoby się odmową duplikatu. Test podmienia `QInputDialog` na datę w roku panelu."""
    _wymagaj_ze_rok_minal()
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_z_wpisami_bez_domkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)

        wywolania_danych: list[int] = []
        oryginalne_dane = polecenia.pobierz_dane_rozliczenia_rocznego

        def _sledz_dane(cfg, conn, rok, *, kontekst):
            wywolania_danych.append(rok)
            return oryginalne_dane(cfg, conn, rok, kontekst=kontekst)

        monkeypatch.setattr(
            polecenia, "pobierz_dane_rozliczenia_rocznego", _sledz_dane
        )

        plik = tmp_path / "nowy-zalacznik.pdf"
        plik.write_bytes(b"%PDF-1.4 nowy zalacznik")
        # `QFileDialog` nie jest łapany przez `zapadka_okien_bledu`
        # (conftest łata wyłącznie `QMessageBox`) — bez tego podstawienia
        # bieg bezekranowy stanąłby na prawdziwym oknie wyboru pliku.
        monkeypatch.setattr(
            ekran_modul.QFileDialog,
            "getOpenFileName",
            staticmethod(lambda *a, **k: (str(plik), "")),
        )
        # Pytanie o datę dokumentu: 15.03 w roku ekranu; program jej nie zgaduje.
        monkeypatch.setattr(
            ekran_modul.QInputDialog,
            "getText",
            staticmethod(lambda *a, **k: (f"{ROK}-03-15", True)),
        )

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert wywolania_danych == [ROK]
        assert _liczba_dokumentow(sciezka_bazy) == 0
        assert ekran._przycisk_zalacznik.isEnabled()

        # Po rejestracji zlecone są trzy odpowiedzi: zapis załącznika i odświeżenie
        # danych oraz strat. Tekst „Nie dodano…” jest już ustawiony przez pierwsze
        # ładowanie, więc nie nadaje się na dowód odświeżenia — czekamy na komplet.
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_ZALACZNIK,
            ekran_modul._POL_DANE,
            ekran_modul._POL_STRATY,
        ):
            ekran._przycisk_zalacznik.click()
        assert _liczba_dokumentow(sciezka_bazy) == 1
        assert wywolania_danych == [ROK, ROK]
        assert ekran._tabela_zalacznikow.rowCount() == 1
        # Rejestracja z okna zapisuje plik pod nazwą z prefiksem skrótu SHA-256 (`<12 znaków>-nazwa`).
        assert ekran._tabela_zalacznikow.item(0, 0).text().endswith(f"-{plik.name}")
        assert ekran._tabela_zalacznikow.item(0, 1).text() == f"{ROK}-03-15"
        assert ekran._pusty_zalaczniki.text() == ""
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_duplikat_zalacznika_jest_komunikatem_a_nie_awaria(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """MUTACJA-DOWOD: usunięcie z `_blad` gałęzi
    `isinstance(wyjatek, DuplikatDokumentuError)` — ten sam plik dodany
    drugi raz otwierałby okno BŁĘDU DOMENOWEGO (ikona ostrzeżenia, tytuł
    „DuplikatDokumentuError”), czyli program zgłaszałby usterkę tam,
    gdzie stan bazy jest poprawny: plik już jest w rejestrze, a to jest
    komunikat, nie awaria."""
    _wymagaj_ze_rok_minal()
    plik = tmp_path / "juz-jest.pdf"

    def _przygotuj(conn: sqlite3.Connection) -> None:
        _rok_z_wpisami_bez_domkniecia(conn)
        plik.write_bytes(b"%PDF-1.4 te same bajty")
        uslugi_dokumenty.zarejestruj_plik(
            conn, plik, rodzaj="inny", kontekst=kontekst_testowy()
        )

    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _przygotuj
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)
        monkeypatch.setattr(
            ekran_modul.QFileDialog,
            "getOpenFileName",
            staticmethod(lambda *a, **k: (str(plik), "")),
        )
        monkeypatch.setattr(
            ekran_modul.QInputDialog,
            "getText",
            staticmethod(lambda *a, **k: (f"{ROK}-03-15", True)),
        )

        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)
        assert _liczba_dokumentow(sciezka_bazy) == 1

        ekran._przycisk_zalacznik.click()
        qtbot.waitUntil(
            lambda: any(
                w.metoda == "information" for w in zapadka_okien_bledu.statyczne
            ),
            timeout=5000,
        )

        # Okno BŁĘDU (`.exec` na instancji `QMessageBox`) nie padło ani razu.
        assert list(zapadka_okien_bledu) == []
        komunikat = [
            w for w in zapadka_okien_bledu.statyczne if w.metoda == "information"
        ][-1]
        assert "już jest" in komunikat.tytul.lower()
        assert _liczba_dokumentow(sciezka_bazy) == 1
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_zalacznik_bez_daty_dokumentu_pokazuje_uzupelnij_i_nie_rejestruje(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Pusta data dokumentu kończyła się po cichu: plik nie wchodził do rejestru i okno nie mówiło dlaczego.
    Teraz okno pokazuje „Uzupełnij” i nie zleca rejestracji ani nie blokuje ekranu."""
    _wymagaj_ze_rok_minal()
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_z_wpisami_bez_domkniecia
    )
    try:
        ekran = EkranRozliczenieRoczne(cfg, watek)
        qtbot.addWidget(ekran)
        plik = tmp_path / "bez-daty.pdf"
        plik.write_bytes(b"%PDF-1.4 bez daty")
        monkeypatch.setattr(
            ekran_modul.QFileDialog,
            "getOpenFileName",
            staticmethod(lambda *a, **k: (str(plik), "")),
        )
        monkeypatch.setattr(
            ekran_modul.QInputDialog,
            "getText",
            staticmethod(lambda *a, **k: ("   ", True)),
        )
        _pokaz_i_poczekaj(qtbot, pomost_zadan, ekran)

        ekran._przycisk_zalacznik.click()

        assert [w.metoda for w in zapadka_okien_bledu.statyczne] == ["warning"]
        assert zapadka_okien_bledu.statyczne[0].tekst.startswith("Uzupełnij: data dokumentu")
        # Ekran w trakcie zlecenia wyłącza ten przycisk, więc włączony znaczy, że nic nie zostało zlecone.
        assert ekran._przycisk_zalacznik.isEnabled()
        assert _liczba_dokumentow(sciezka_bazy) == 0
    finally:
        watek.zatrzymaj()
        watek.wait()

# --- stan 1 (ładowanie) -----------------------------------------------

def test_stan_1_ladowanie_pokazuje_szesc_pozycji_sprawdzam(
    qtbot, watek_gotowy, pomost_zadan
):
    """MUTACJA-DOWOD: usunięcie z `_zlec_dane` wywołania
    `_ustaw_ladowanie(rok)` — między kliknięciem „Pokaż” a odpowiedzią z
    wątku bazy na ekranie zostawałaby POPRZEDNIA odpowiedź, wyglądająca
    jak bieżąca. Kontrakt (stan 1) wymaga kafli „—” i sześciu pozycji w
    stanie „sprawdzam…”."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_rok.setText(str(ROK))
    # Bez czekania na odpowiedź: stan 1 to dokładnie chwila PRZED nią. „Pokaż” woła `_zlec_dane`, który
    # ustawia ładowanie przed wysłaniem zlecenia; bez `qtbot.wait` odpowiedź wątku nie zdąży dojść do ekranu.
    ekran._pokaz()

    assert ekran._dane is None
    assert ekran._kafel_przychody.text() == "—"
    assert _statusy(ekran) == ["sprawdzam…"] * len(
        uslugi_podatki.NAZWY_POZYCJI_LISTY_KONTROLNEJ
    )
    assert not ekran._przycisk_przygotuj.isEnabled()
    assert not ekran._przycisk_zalacznik.isEnabled()

def test_brak_roku_pokazuje_ostrzezenie_nie_wysyla_zlecenia(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """Puste pole „Rok rozliczeniowy” nie ma prawa pójść do wątku bazy —
    `int("")` wybuchłby dopiero po drugiej stronie granicy, jako błąd
    techniczny zamiast prośby o uzupełnienie pola."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    liczba_przed = len(pomost_zadan.wyniki)
    ekran._pokaz()
    qtbot.wait(50)

    assert len(pomost_zadan.wyniki) == liczba_przed
    assert [w.metoda for w in zapadka_okien_bledu.statyczne] == ["warning"]

def test_nieliczbowy_rok_pokazuje_ostrzezenie_nie_wysyla_zlecenia(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    cfg, watek, _ = watek_gotowy
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_rok.setText("dwa tysiące")
    liczba_przed = len(pomost_zadan.wyniki)
    ekran._pokaz()
    qtbot.wait(50)

    assert len(pomost_zadan.wyniki) == liczba_przed
    assert [w.metoda for w in zapadka_okien_bledu.statyczne] == ["warning"]


# --- straty z lat ubiegłych: odliczanie z dialogu -------------------------

#: Rok odliczenia w testach strat. Rok odliczenia to ROK ROZLICZENIA ekranu
#: (`_rok_zlecony`), a reguły strat w rejestrze obowiązują od 1.01.2026 —
#: odliczenie za rok 2025 kończyłoby się `podatki.brak_reguly` niezależnie
#: od kwoty, więc test odmowy ponad 50% musiałby sprawdzać brak reguły
#: zamiast limitu udziału.
ROK_STRAT = 2026

def _rok_i_strata_dla_okna(conn: sqlite3.Connection) -> None:
    """Rok 2026 zamknięty z dochodem +80 000 zł (jedna faktura, koszty zero) i
    stratą 100 000 zł z roku 2025 przepisaną ręcznie. Odliczenie za 2026 ma
    najwyżej 50 000 zł (50% straty, art. 9 ust. 3) i mieści się w dochodzie
    roku, więc odmowa (60 000 zł) i sukces (50 000 zł) rozchodzą się dokładnie
    na limicie, a nie na innym sprawdzeniu."""
    zasiej_zbieg_tytulow(conn, od=date(ROK_STRAT, 1, 1))
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK_STRAT, data_spisu=date(ROK_STRAT, 1, 1), wartosc=Decimal("0")
    )
    kpir_model.zaksieguj_przychod(
        conn,
        rok=ROK_STRAT,
        miesiac=f"{ROK_STRAT}-01",
        data_zdarzenia=date(ROK_STRAT, 1, 10),
        kraj_kontrahenta="PL",
        nip_kontrahenta="9990001122",
        nazwa_kontrahenta="Kontrahent",
        opis="Faktura 1",
        kwota_netto=Decimal("80000"),
        nip_pracodawcow=[],
    )
    conn.commit()
    for numer_miesiaca in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK_STRAT}-{numer_miesiaca:02d}")
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=ROK_STRAT, data_spisu=date(ROK_STRAT, 12, 31), wartosc=Decimal("0")
    )
    straty.wstaw_strate(
        conn,
        rok_powstania=2025,
        kwota=Decimal("100000"),
        pochodzenie="reczne",
        odliczono_przed_programem=Decimal("0"),
        jednorazowe_przed_programem=False,
        uwagi=None,
    )

def _formularz_odliczenia_przyjmuje(monkeypatch, kwota: str) -> None:
    """Dialog odliczenia przyjmuje się z wpisaną kwotą w polu „Kwota odliczenia";
    wybór „jednorazowo" zostaje niezaznaczony, bo test odlicza do 50%."""
    def _przyjmij(self):
        self._pola["kwota"].setText(kwota)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_modul._FormularzStratyDialog, "exec", _przyjmij)

def _odliczenia_w_bazie(sciezka_bazy) -> list[tuple[int, str, int, int]]:
    return _z_dysku(
        sciezka_bazy,
        lambda c: [
            (int(w[0]), str(w[1]), int(w[2]), int(w[3]))
            for w in c.execute("SELECT strata_id, kwota, rok, jednorazowe FROM strata_odliczenie")
        ],
    )

def _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_i_strata_dla_okna
    )
    ekran = EkranRozliczenieRoczne(cfg, watek)
    qtbot.addWidget(ekran)
    # `_zlec_dane` wysyła dwa zlecenia (dane i straty). Czekamy na oba przez pomost:
    # samo `_POL_DANE` zostawiało wynik strat w kolejce, a tabela strat jest czyszczona
    # przy każdym odświeżeniu.
    with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_DANE, ekran_modul._POL_STRATY):
        ekran._pole_rok.setText(str(ROK_STRAT))
        ekran._pokaz()
    ekran._tabela_strat.selectRow(0)
    return cfg, watek, sciezka_bazy, ekran

def _lata_strat_w_bazie(sciezka_bazy) -> list[int]:
    return _z_dysku(
        sciezka_bazy,
        lambda c: [
            int(w[0])
            for w in c.execute("SELECT rok_powstania FROM strata_z_lat ORDER BY rok_powstania")
        ],
    )


def test_dodanie_straty_zapisuje_wiersz_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dodanie straty z formularza zapisuje wiersz `strata_z_lat`. Dialog jest
    tylko formularzem tekstowym, więc jego wartości podstawiam wprost; test
    sprawdza zapis w bazie, a nie układ pól.

    MUTACJA-DOWOD: usunięcie `self._kontekst.wyslij` z `_dodaj_strate` — nic nie
    trafia do bazy, a czekanie na `_POL_STRATY_ZAPIS` kończy się `TimeoutError`.
    Oczekiwane lata: 2025 (strata z fixture) i 2024 (dodana), więc dwa wiersze.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(
        qtbot, pomost_zadan, tmp_path
    )
    try:
        assert _lata_strat_w_bazie(sciezka_bazy) == [2025]
        monkeypatch.setattr(
            ekran_modul._FormularzStratyDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(
            ekran_modul._FormularzStratyDialog,
            "wartosci",
            lambda self: {
                "rok": "2024",
                "kwota": "30000",
                "odliczono_przed": "0",
                "jednorazowe_przed_programem": "nie",
                "uwagi": "",
            },
        )
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STRATY_ZAPIS):
            ekran._przycisk_dodaj_strate.click()
        assert _lata_strat_w_bazie(sciezka_bazy) == [2024, 2025]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowane_usuniecie_straty_zostawia_wiersz(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Anulowane potwierdzenie usunięcia zostawia stratę w bazie.

    MUTACJA-DOWOD: usunięcie `if not potwierdz_nieodwracalne(...): return` w
    `_usun_strate` — strata 100 000 zł znika mimo odmowy użytkownika.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(
        qtbot, pomost_zadan, tmp_path
    )
    try:
        monkeypatch.setattr(
            ekran_modul, "potwierdz_nieodwracalne", lambda *args, **kwargs: False
        )
        ekran._przycisk_usun_strate.click()
        qtbot.wait(100)
        assert _lata_strat_w_bazie(sciezka_bazy) == [2025]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przyjete_usuniecie_straty_usuwa_wiersz(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Przyjęte potwierdzenie usuwa stratę bez odliczeń.

    MUTACJA-DOWOD: zastąpienie `potwierdzone_w_dialogu(self._watek, polecenia.usun_strate)`
    pustym wywołaniem `_kontekst.wyslij` bez funkcji usuwającej — wiersz zostaje.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(
        qtbot, pomost_zadan, tmp_path
    )
    try:
        monkeypatch.setattr(
            ekran_modul, "potwierdz_nieodwracalne", lambda *args, **kwargs: True
        )
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STRATY_ZAPIS):
            ekran._przycisk_usun_strate.click()
        assert _lata_strat_w_bazie(sciezka_bazy) == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def _przyjmij_pola(monkeypatch, **pola: str) -> None:
    """Formularz straty przyjmuje się z wpisanymi polami. Działa dla każdego dialogu tego okna."""

    def _przyjmij(self):
        for klucz, tekst in pola.items():
            self._pola[klucz].setText(tekst)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ekran_modul._FormularzStratyDialog, "exec", _przyjmij)


def _odlicz_50000_w_oknie(qtbot, pomost_zadan, ekran, monkeypatch) -> None:
    """Odliczenie 50 000 zł za 2026 (ręcznie: 50% z 100 000 zł), bez jednorazowego: wiersz nr 1 w `strata_odliczenie`."""
    _przyjmij_pola(monkeypatch, kwota="50000")
    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_STRATY_ZAPIS, ekran_modul._POL_DANE, ekran_modul._POL_STRATY
    ):
        ekran._przycisk_odlicz.click()


def test_anulowane_usuniecie_odliczenia_zostawia_wiersz(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """C334#2: „Usuń odliczenie…” z odrzuconym potwierdzeniem zostawia wiersz odliczenia 50 000 zł za 2026.

    MUTACJA-DOWOD: usunięcie `if not potwierdz_nieodwracalne(...): return` w `_usun_odliczenie`: odliczenie
    znika mimo odmowy użytkownika.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path)
    try:
        _odlicz_50000_w_oknie(qtbot, pomost_zadan, ekran, monkeypatch)
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "50000.00", 2026, 0)]
        _przyjmij_pola(monkeypatch, odliczenie="1")
        monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *args, **kwargs: False)
        ekran._przycisk_usun_odliczenie.click()
        qtbot.wait(100)
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "50000.00", 2026, 0)]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_przyjete_usuniecie_odliczenia_usuwa_wiersz(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """C334#2: przyjęte potwierdzenie „Usuń odliczenie…” usuwa wiersz odliczenia, a strata 100 000 zł zostaje.

    MUTACJA-DOWOD: zastąpienie `potwierdzone_w_dialogu(self._watek, polecenia.usun_odliczenie_straty)` pustym
    wywołaniem bez funkcji usuwającej: wiersz odliczenia zostaje.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path)
    try:
        _odlicz_50000_w_oknie(qtbot, pomost_zadan, ekran, monkeypatch)
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "50000.00", 2026, 0)]
        _przyjmij_pola(monkeypatch, odliczenie="1")
        monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", lambda *args, **kwargs: True)
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_STRATY_ZAPIS):
            ekran._przycisk_usun_odliczenie.click()
        assert _odliczenia_w_bazie(sciezka_bazy) == []
        assert _lata_strat_w_bazie(sciezka_bazy) == [2025]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_usuniecie_odliczenia_pokazuje_rok_straty_i_opis_odliczenia(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Pytanie o usunięcie odliczenia podaje rok powstania straty i opis odliczenia z tabeli.

    Odliczenie 10 000 zł za 2026 (ręcznie: pkt 1, do udziału) od straty z 2025. Opis to `za 2026: 10000,00 (do udziału, pkt 1)`.

    MUTACJA-DOWOD: pytanie zbudowane tylko z numeru odliczenia (sprzed zmiany) — asercja na rok 2025 i opis pada.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path)
    try:
        _przyjmij_pola(monkeypatch, kwota="10000")
        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_STRATY_ZAPIS, ekran_modul._POL_DANE, ekran_modul._POL_STRATY
        ):
            ekran._przycisk_odlicz.click()
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "10000.00", 2026, 0)]
        _przyjmij_pola(monkeypatch, odliczenie="1")
        pytania: list[tuple] = []

        def _zapamietaj(*args, **kwargs) -> bool:
            pytania.append(args)
            return False

        monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", _zapamietaj)
        ekran._przycisk_usun_odliczenie.click()
        assert len(pytania) == 1
        tresc = " ".join(str(czesc) for czesc in pytania[0])
        assert "2025" in tresc
        assert "za 2026: 10000,00 (do udziału, pkt 1)" in tresc
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_nieznany_numer_odliczenia_nie_pyta_i_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Numer, którego nie ma w tabeli strat, daje ostrzeżenie: bez pytania o usunięcie i bez zlecenia do usługi.

    MUTACJA-DOWOD: usunięcie sprawdzenia numeru w `_usun_odliczenie` — pytanie o usunięcie pada i zlecenie idzie
    do usługi z numerem 999.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path)
    try:
        _przyjmij_pola(monkeypatch, kwota="10000")
        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_STRATY_ZAPIS, ekran_modul._POL_DANE, ekran_modul._POL_STRATY
        ):
            ekran._przycisk_odlicz.click()
        _przyjmij_pola(monkeypatch, odliczenie="999")
        pytania: list[tuple] = []

        def _zapamietaj(*args, **kwargs) -> bool:
            pytania.append(args)
            return False

        monkeypatch.setattr(ekran_modul, "potwierdz_nieodwracalne", _zapamietaj)
        liczba_przed = len(pomost_zadan.wyniki)
        ekran._przycisk_usun_odliczenie.click()
        qtbot.wait(100)
        assert pytania == []
        assert len(pomost_zadan.wyniki) == liczba_przed
        ostrzezenia = [w for w in zapadka_okien_bledu.statyczne if w.metoda == "warning"]
        assert len(ostrzezenia) == 1
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "10000.00", 2026, 0)]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wylicz_z_ksiag_za_rok_z_dochodem_odmawia_bez_straty(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """C334#2: „Wylicz z ksiąg…” za 2026 rok (zamknięty, dochód +80 000 zł) nie wylicza straty i odmawia kodem
    `podatki.strata_brak_w_roku`. Wiersz `strata_z_lat` zostaje bez zmian.

    MUTACJA-DOWOD: podpięcie `_przycisk_z_ksiag` pod `_dodaj_strate` albo pod `polecenia.dodaj_strate`: nowa strata
    powstaje albo okno pokazuje inny kod.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path)
    try:
        _przyjmij_pola(monkeypatch, rok="2026", odliczono_przed="0", jednorazowe_przed_programem="nie")
        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
            ekran._przycisk_z_ksiag.click()
        assert len(zapadka_okien_bledu) == 1
        assert zapadka_okien_bledu[0].tytul == "podatki.strata_brak_w_roku"
        assert _lata_strat_w_bazie(sciezka_bazy) == [2025]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odliczenie_jednorazowe_zapisuje_flage(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """C334#2: pole „Jednorazowo” trafia do bazy jako `jednorazowe = 1`. Ręcznie: limit jednorazowy to
    min(5 000 000 zł, 100 000 zł nieodliczonej straty, 80 000 zł dochodu 2026) = 80 000 zł, więc 50 000 zł się mieści.

    MUTACJA-DOWOD: `polecenia.odlicz_strate(..., jednorazowe=dialog.jednorazowe())` zamienione na `jednorazowe=False`:
    kolumna zostaje 0 i test pada.
    """
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(qtbot, pomost_zadan, tmp_path)
    try:
        _przyjmij_pola(monkeypatch, kwota="50000")
        monkeypatch.setattr(ekran_modul._FormularzStratyDialog, "jednorazowe", lambda self: True)
        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_STRATY_ZAPIS, ekran_modul._POL_DANE, ekran_modul._POL_STRATY
        ):
            ekran._przycisk_odlicz.click()
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "50000.00", 2026, 1)]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odliczenie_ponad_polowe_odmowa_w_oknie_nie_zapisuje(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Odmowa usługi (ponad 50% straty, art. 9 ust. 3) wraca do okna jako
    komunikat błędu domenowego, a zapis NIE powstaje: odliczenie 60 000 zł
    przekracza 50% z 100 000 zł. Jedyną rzeczą, która tu strzeże bazy, jest
    odmowa usługi na drodze okno → wątek → usługa — mutacja ją omijająca
    zostawiłaby okno z potwierdzeniem i bazę z odliczeniem ponad limit."""
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(
        qtbot, pomost_zadan, tmp_path
    )
    try:
        _formularz_odliczenia_przyjmuje(monkeypatch, "60000")
        # Odmowa wraca z wątku jako błąd polecenia zapisu straty, nie jako wynik,
        # więc czekamy na sygnał błędu z pomostu, a nie na okno.
        with qtbot.waitSignal(pomost_zadan.blad, timeout=5000):
            ekran._przycisk_odlicz.click()
        assert len(zapadka_okien_bledu) == 1
        assert zapadka_okien_bledu[0].tytul == "podatki.strata_limit_udzialu"
        assert _odliczenia_w_bazie(sciezka_bazy) == []
        assert "za 2026" not in ekran._tabela_strat.item(0, 8).text()
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_odliczenie_do_polowy_zapisuje_i_odswieza_ekran(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Odliczenie dokładnie DO limitu (50 000 zł = 50% z 100 000 zł) zapisuje
    wiersz odliczenia, potwierdza komunikatem i odświeża tabelę strat. Dowód
    zapisu jest w wierszu bazy odczytanym z dysku, nie w komunikacie okna."""
    cfg, watek, sciezka_bazy, ekran = _ekran_z_strata_i_zaznaczeniem(
        qtbot, pomost_zadan, tmp_path
    )
    try:
        _formularz_odliczenia_przyjmuje(monkeypatch, "50000")
        # Po zapisie okno odświeża dane i straty. Tabela strat jest czyszczona na
        # starcie odświeżenia, więc czekamy na komplet trzech odpowiedzi, nie na tekst komórki.
        with pomost_zadan.czekaj_na(
            qtbot,
            ekran_modul._POL_STRATY_ZAPIS,
            ekran_modul._POL_DANE,
            ekran_modul._POL_STRATY,
        ):
            ekran._przycisk_odlicz.click()
        assert len(zapadka_okien_bledu.statyczne) == 1
        assert zapadka_okien_bledu.statyczne[0].tytul == "Straty z lat ubiegłych"
        assert _odliczenia_w_bazie(sciezka_bazy) == [(1, "50000.00", 2026, 0)]
        assert "za 2026: 50000,00" in ekran._tabela_strat.item(0, 8).text()
    finally:
        watek.zatrzymaj()
        watek.wait()
