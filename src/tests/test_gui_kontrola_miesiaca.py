"""Ekran „Rozliczenie miesiąca — Kontrola" (b, krok 3 z 7) —
.

Pierwszy z pięciu ekranów procesu i jedyny mutujący (`gui.polecenia.
oznacz_kontrole_zakonczona`) — zakres tego pliku jest CELOWO węższy niż
pełny ekran Kontrola: brak kafli liczbowych, panelu porównania duplikatu i
kart blokad z ekranu Bank, bo ich adaptery (`uslugi.dokumenty.porownaj_
duplikat`, `oznacz_duplikat` i pokrewne) nie są dziś „podłogą gotową".
Ten plik sprawdza to, co ekran naprawdę robi: pokazuje `stan.kroki[2].
problemy` w tabeli i gestuje jeden przycisk mutujący DOKŁADNIE tym samym
warunkiem, który sprawdza funkcja usługowa.

Dwa poziomy testów, wzorem `test_gui_zamkniecia.py`:

1. Adapter `gui.polecenia.oznacz_kontrole_zakonczona` bez Qt w ogóle.
2. Pełny ekran (`EkranKontrolaMiesiaca`) przez wątek roboczy."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date

import pytest
from PySide6.QtWidgets import QHeaderView, QMessageBox, QTableWidget, QTableWidgetItem

from eliczydlo.core import db
from eliczydlo.bledy import RozliczenieError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import kontrola_miesiaca as ekran_modul
from eliczydlo.gui.screens.kontrola_miesiaca import EkranKontrolaMiesiaca
from eliczydlo.gui.watek_bazy import WatekBazy

from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

ROK = 2026
OKRES = f"{ROK}-01"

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

def _dodaj_niezaksiegowana_fakture_sprzedazy(
    conn: sqlite3.Connection, *, numer: str, data_wystawienia: str
) -> None:
    """Faktura `status='wyslana'` bez wpisu w KPiR i bez wiersza w
    rejestrze VAT — dokładnie warunek `uslugi.faktury.niezaksiegowane`,
    czyli krok 3 dostaje jeden problem `faktura_sprzedazy_niekompletna`
    (wzorem `tests/test_uslugi_rozliczenie.py::_dodaj_fakture_sprzedazy`)."""
    conn.execute(
        """
        INSERT INTO faktura_sprzedazy
            (numer, rok, nr_w_roku, data_wystawienia, nabywca_nip, nabywca_nazwa,
             netto, vat, brutto, status)
        VALUES (?, ?, 1, ?, '2222222222', 'Nabywca', '100.00', '23.00', '123.00',
                'wyslana')
        """,
        (numer, int(data_wystawienia[:4]), data_wystawienia),
    )
    conn.commit()

def _wpisy_dziennika(conn: sqlite3.Connection, operacja: str) -> list[sqlite3.Row]:
    from eliczydlo.core import dziennik

    return [w for w in dziennik.wpisy(conn) if w["operacja"] == operacja]

# --- Adapter (bez Qt) --------------------------------------------------

@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    oznacz_podmiot(polaczenie)
    yield polaczenie
    polaczenie.close()

@pytest.fixture
def kontekst() -> Kontekst:
    return kontekst_testowy()

def test_oznacz_kontrole_zakonczona_bez_problemow_zapisuje_w_dzienniku(
    tmp_path, conn, kontekst
):
    cfg = _cfg(tmp_path)

    polecenia.oznacz_kontrole_zakonczona(cfg, conn, OKRES, kontekst=kontekst)

    wpisy = _wpisy_dziennika(conn, "kontrola_miesiaca.zakonczona")
    assert len(wpisy) == 1

def test_oznacz_kontrole_zakonczona_z_problemami_odmawia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _dodaj_niezaksiegowana_fakture_sprzedazy(
        conn, numer=f"FS/{ROK}/1", data_wystawienia=f"{OKRES}-15"
    )

    with pytest.raises(RozliczenieError):
        polecenia.oznacz_kontrole_zakonczona(cfg, conn, OKRES, kontekst=kontekst)

    assert _wpisy_dziennika(conn, "kontrola_miesiaca.zakonczona") == []

# --- Ekran (przez wątek roboczy) ---------------------------------------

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

def test_tabela_problemow_zachowuje_noselection_i_tryby_kolumn(qtbot, watek_gotowy, pomost_zadan):
    """Naprawa: `zastosuj_wyglad_tabeli`
    (`powloka.py`) ustawia WSZYSTKIE kolumny na `Interactive` i
    `SelectionMode` na `SingleSelection` — wołane PO `setSelectionMode
    (NoSelection)`/trybach kolumn kasowałoby oba nadpisania z powrotem.
    Naprawa przeniosła za helper tryby kolumn, ale przeoczyła
    `SelectionMode`, który został PRZED nim i był cofany. Ta tabela jest
    czysto informacyjna (żaden wiersz nie ma osobnej akcji do zaznaczenia
    — `_KOLUMNY` to same kolumny tekstowe), więc zaznaczalny wiersz byłby
    mylącym dodatkiem sugerującym interakcję, której nie ma. Odczyt
    programowy, nie zrzut: `selectionMode`/`sectionResizeMode` mówią
    wprost, co Qt naprawdę ustawił, zamiast polegać na tym, że akurat tak
    wygląda na obrazku."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)

    tabela = ekran._tabela_problemow
    assert tabela.selectionMode() == QTableWidget.SelectionMode.NoSelection

    naglowek = tabela.horizontalHeader()
    assert naglowek.sectionResizeMode(0) == QHeaderView.ResizeMode.ResizeToContents
    assert naglowek.sectionResizeMode(1) == QHeaderView.ResizeMode.ResizeToContents
    assert naglowek.sectionResizeMode(2) == QHeaderView.ResizeMode.Stretch
    assert naglowek.sectionResizeMode(3) == QHeaderView.ResizeMode.ResizeToContents


def test_dzialanie_zostaje_w_polu_przy_928_px_i_dlugim_problemie(qtbot, watek_gotowy):
    """Stos ekranów 928 px, długi „Problem”: kolumna „Działanie” (ostatnia) mieści się w polu
    tabeli. „Problem” jest rozciągany i bierze resztę panelu, a „Działanie” ma granicę z
    `zastosuj_wyglad_tabeli`. Test sprawdza skutek (kolumna w polu), a nie tryb kolumny."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)
    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)

    tabela = ekran._tabela_problemow
    tabela.setRowCount(1)
    wartosci = (
        "Wysoki",
        "FV/2026/12/000123",
        "Faktura zakupu pobrana z KSeF, jeszcze niezaksięgowana, sprzedawca Przykładowa Spółka, "
        "brutto 1 230,00 zł, wystawiona 2026-12-10",
        "Przejdź do ekranu Zakupy i zaksięguj fakturę przed zamknięciem miesiąca",
    )
    for kolumna, tekst in enumerate(wartosci):
        tabela.setItem(0, kolumna, QTableWidgetItem(tekst))

    ekran.resize(928, 700)
    ekran.show()
    qtbot.waitExposed(ekran)

    kolumna = 3
    prawa = tabela.columnViewportPosition(kolumna) + tabela.horizontalHeader().sectionSize(kolumna)
    pole = tabela.viewport().width()
    assert prawa <= pole, f"Działanie kończy się na {prawa} px, a pole tabeli ma {pole} px"


def test_brak_okresu_pokazuje_ostrzezenie_nie_wysyla_zlecenia(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)

    wolania: list[tuple] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda *a, **k: wolania.append(a) or QMessageBox.StandardButton.Ok
    )

    liczba_przed = len(pomost_zadan.wyniki)
    ekran._pokaz()
    qtbot.wait(50)

    assert len(wolania) == 1
    assert len(pomost_zadan.wyniki) == liczba_przed

def test_bramka_zakoncz_zablokowana_gdy_sa_problemy(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: _dodaj_niezaksiegowana_fakture_sprzedazy(
            conn, numer=f"FS/{ROK}/1", data_wystawienia=f"{OKRES}-15"
        ),
    )
    try:
        ekran = EkranKontrolaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        ekran._pole_okres.setText(OKRES)
        ekran._pokaz()
        qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)

        assert ekran._tabela_problemow.rowCount() == 1
        assert not ekran._przycisk_zakoncz.isEnabled()
        assert "1" in ekran._przycisk_zakoncz.toolTip()
        assert "rozwiąż" in ekran._werdykt.text().lower()
    finally:
        watek.zatrzymaj()
        watek.wait()

def test_bramka_zakoncz_wlaczona_gdy_brak_problemow(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)

    assert ekran._tabela_problemow.rowCount() == 0
    assert ekran._przycisk_zakoncz.isEnabled()
    assert "nie znalazła" in ekran._werdykt.text().lower()

def test_ustaw_okres_wpisuje_miesiac_i_czyta_dopiero_przy_odswiez(qtbot, watek_gotowy, monkeypatch):
    """Miesiąc z nagłówka wchodzi przez `ustaw_okres`: pole pokazuje go od razu, a ukryty ekran nie czyta
    bazy. Odczyt zleca dopiero `odswiez`."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)
    wyslane: list[tuple] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    ekran.ustaw_okres("2026-10")

    assert ekran._pole_okres.text() == "2026-10"
    assert wyslane == []
    ekran.odswiez()
    assert any(a[1] == ekran_modul._POL_STAN and a[3] == "2026-10" for a in wyslane)


def _dziennik_ma_wpis_zakonczenia(sciezka_bazy) -> bool:
    conn = db.polacz(sciezka_bazy)
    try:
        return bool(_wpisy_dziennika(conn, "kontrola_miesiaca.zakonczona"))
    finally:
        conn.close()

def test_oznaczenie_kontroli_z_ekranu_mutuje_i_odswieza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny na poziomie ekranu: kliknięcie realnie pisze do
    dziennika, a ekran po odpowiedzi sam odświeża stan (drugie pobranie
    dostaje ten sam, nadal pusty, `problemy`).

: bramka po zakończeniu nie ZMIENIA wartości widocznych na
    ekranie — bo `oznacz_kontrole_zakonczona` odmawia, gdy `problemy`
    niepuste (patrz `test_bramka_zakoncz_zablokowana_gdy_sa_problemy`),
    więc udany klik zawsze zaczyna i kończy z tym samym, pustym stanem.
    Sama zgodność stanu PRZED i PO nie dowodzi więc, że ekran naprawdę
    wysłał DRUGIE zlecenie — dowodziłaby tego samego nawet bez
    `self._pokaz` w `_wynik_gotowy`. Licznik wywołań `polecenia.
    pobierz_stan_rozliczenia_miesiaca` mierzy mechanizm wprost:
    Mutacja, która by to złapała: usunięcie `self._pokaz` z gałęzi `_POL_ZAKONCZ`
    zostawia licznik na 1 i `qtbot.waitUntil` niżej kończy się realnym
    `TimeoutError`, nie przechodzi po cichu."""
    cfg, watek, sciezka_bazy = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)
    monkeypatch.setattr(
        QMessageBox, "information", lambda *a, **k: QMessageBox.StandardButton.Ok
    )

    wywolania_stanu: list[str] = []
    oryginalna_pobierz_stan = polecenia.pobierz_stan_rozliczenia_miesiaca

    def _sledz_pobranie_stanu(cfg, conn, okres, *, kontekst):
        wywolania_stanu.append(okres)
        return oryginalna_pobierz_stan(cfg, conn, okres, kontekst=kontekst)

    monkeypatch.setattr(
        polecenia, "pobierz_stan_rozliczenia_miesiaca", _sledz_pobranie_stanu
    )

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(
        lambda: ekran._stan is not None and ekran._przycisk_zakoncz.isEnabled(),
        timeout=5000,
    )
    assert len(wywolania_stanu) == 1

    ekran._zakoncz_kontrole()
    qtbot.waitUntil(lambda: _dziennik_ma_wpis_zakonczenia(sciezka_bazy), timeout=5000)

    # Odbiorca odświeżenia: DRUGIE zlecenie stanu wysłane samo, bez
    # kolejnego kliknięcia „Pokaż" — to jest „odświeża", nie tylko
    # „mutuje". Ekran ląduje w tym samym, poprawnym stanie co świeże
    # pobranie bez problemów (`test_bramka_zakoncz_wlaczona_gdy_brak_
    # problemow`).
    qtbot.waitUntil(lambda: len(wywolania_stanu) == 2, timeout=5000)
    assert ekran._tabela_problemow.rowCount() == 0
    assert ekran._przycisk_zakoncz.isEnabled()
    assert "nie znalazła" in ekran._werdykt.text().lower()

def test_blad_odczytu_po_udanym_pokazie_nie_zostawia_stanu_czystego(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 5: jeżeli DRUGIE
    „Pokaż" (po udanym pierwszym) padnie, ekran nie może zostawić na
    widoku tabeli i zdania z PIERWSZEGO, udanego biegu — inaczej właściciel
    patrzący na „Kontrola nie znalazła nieprawidłowości" po prostu nie
    wie, że to jest wynik sprzed błędu, nie odpowiedź na jego bieżące
    żądanie. Pusta tabela bez zdania błędu wyglądałaby dodatkowo jak stan
    3 ("nic nie blokuje"), czyli twierdzenie ODWROTNE od „stan nieznany"."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)
    assert "nie znalazła" in ekran._werdykt.text().lower()
    assert ekran._przycisk_zakoncz.isEnabled()

    def _wybuchnij(cfg, conn, okres, *, kontekst):
        raise RuntimeError("baza zwróciła błąd")

    monkeypatch.setattr(polecenia, "pobierz_stan_rozliczenia_miesiaca", _wybuchnij)

    ekran._pokaz()
    qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

    assert ekran._stan is None
    assert ekran._tabela_problemow.rowCount() == 0
    tekst = ekran._werdykt.text().lower()
    assert "nie znalazła" not in tekst
    assert "błąd odczytu" in tekst
    assert "nieznany" in tekst
    assert not ekran._przycisk_zakoncz.isEnabled()

def test_podmiot_zmieniony_czysci_widok(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._stan is None
    assert ekran._tabela_problemow.rowCount() == 0
    assert ekran._werdykt.text() == ""
    assert not ekran._przycisk_zakoncz.isEnabled()

def test_podmiot_zmieniony_w_trakcie_ladowania_zdejmuje_zaslone(qtbot, watek_gotowy, pomost_zadan):
    """Naprawa: zmiana podmiotu W TRAKCIE odczytu (zasłona już
    widoczna, odpowiedź jeszcze nie wróciła) nie mogła liczyć na to, że
    `_wynik_gotowy` kiedyś zdejmie zasłonę — `PowlokaEkranu.przyjmij`
    odrzuca odpowiedź jako przeterminowaną (inna rewizja po zmianie
    podmiotu), więc te linie NIGDY się nie wykonują dla TEGO żądania.
    Bez jawnego `_ustaw_zajety(False)` w `_podmiot_zmieniony` zasłona
    zostawała na ekranie NA STAŁE — sprawdzone zrzutem, nie testem.

    Brak `qtbot.wait*`/`processEvents` między `_pokaz` a
    `_podmiot_zmieniony` jest tu celowy: kolejkowany sygnał wątku
    roboczego dostarcza się dopiero, gdy pętla zdarzeń dostanie
    sterowanie z powrotem, więc odpowiedź NIE MOŻE wrócić w tej luce —
    scenariusz jest deterministyczny, nie wyścigiem."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranKontrolaMiesiaca(cfg, watek)
    qtbot.addWidget(ekran)

    ekran._pole_okres.setText(OKRES)
    ekran._pokaz()
    # `isHidden`, nie `isVisible`: `ekran` sam nigdy nie dostaje
    # `show` w tym teście (`qtbot.addWidget` go nie woła), więc
    # `isVisible` byłoby fałszywe niezależnie od stanu zasłony —
    # `isHidden` czyta WYŁĄCZNIE własną flagę `_zajetosc`, ignorując
    # widoczność przodków.
    assert not ekran._zajetosc.isHidden()

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._zajetosc.isHidden()
