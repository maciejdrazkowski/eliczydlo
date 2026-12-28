"""Ekran „Zamknięcia" (b): zamknięcie miesiąca i roku —
.

Dwa poziomy testów w tym pliku:

1. Testy adapterów `gui.polecenia.pobierz_miesiace_roku`/`pobierz_
   gotowosc_roku` bez Qt w ogóle — bo błąd, który naprawiały (rok bez
   ŻADNEGO wpisu KPIR podnoszący odmowę `kpir.rok_niekompletny` zamiast zwrócić
   pustą listę), został ZMIERZONY na `test_gui_router_bledow.py`: dwa
   dodatkowe okna błędu przy KAŻDYM starcie programu na świeżej bazie.
   Testy tutaj mierzą PRZYCZYNĘ (adapter), tamten plik mierzy SKUTEK
   (jedno okno) — obie warstwy są celowe, nie duplikatem.
2. Testy pełnego ekranu (`EkranZamkniecia`) przez wątek roboczy, wzorem
   pozostałych ekranów."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.transakcja import transakcja
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens import zamkniecia as ekran_modul
from eliczydlo.gui.screens.zamkniecia import EkranZamkniecia
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie as kpir_zamkniecie
from eliczydlo.kpir import zamkniecie_roku as kpir_zamkniecie_roku
from eliczydlo.uslugi import kpir as uslugi_kpir
from eliczydlo.uslugi import rozliczenie as uslugi_rozliczenie
from eliczydlo.uslugi.rozliczenie import Problem, StanRozliczenia
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot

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


def _wpis_kosztowy(conn: sqlite3.Connection, *, miesiac: str) -> None:
    """Jeden prosty wpis KPIR, ręcznie jako dowód wewnętrzny (bez
    faktury) — wystarczy, żeby miesiąc/rok miał treść do policzenia i
    zamknięcia. `lp` liczone dynamicznie (nie na sztywno `1`) — inaczej
    kolidowałby z wpisem remanentu początkowego, który ZAWSZE zajmuje
    Lp. 1 (`kpir.model.zapisz_remanent_poczatkowy`), gdy oba wpisy
    trafiają do tego samego roku (`_rok_gotowy_do_zamkniecia` niżej)."""
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (ROK,)
    ).fetchone()[0]
    kursor = conn.execute(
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
    assert kursor.lastrowid is not None


def _rok_gotowy_bez_remanentu_koncowego(conn: sqlite3.Connection) -> None:
    """Rok z remanentem początkowym, wpisem kosztowym i wszystkimi
    miesiącami zamkniętymi — ale BEZ remanentu końcowego, żeby test
    mógł go dopiero wpisać przez sam ekran (dowód, że pozycje
    wpisane z ekranu przekładają się na poprawny dochód roczny, nie
    tylko na wiersz w tabeli)."""
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    for numer_miesiaca in range(1, 13):
        kpir_zamkniecie.zamknij_miesiac(conn, f"{ROK}-{numer_miesiaca:02d}")


def _rok_gotowy_do_zamkniecia(conn: sqlite3.Connection) -> None:
    """Rok kompletny wg `waliduj_kompletnosc_roku`: oba remanenty, jeden
    wpis kosztowy w styczniu, wszystkie dwanaście miesięcy zamknięte —
    wzorem `test_uslugi_zamkniecie_roku_bramka.py::_rok_gotowy_do_zamkniecia`."""
    _rok_gotowy_bez_remanentu_koncowego(conn)
    kpir_zamkniecie_roku.zapisz_remanent_koncowy(
        conn, rok=ROK, data_spisu=date(ROK, 12, 31), wartosc=Decimal("0")
    )


# --- Adaptery (bez Qt) ------------------------------------------------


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


def test_pobierz_miesiace_roku_bez_wpisow_daje_pusta_liste_nie_wyjatek(
    tmp_path, conn, kontekst
):
    """dowód mutacyjny: przed naprawą `kpir.zamkniecie_roku.
    miesiace_roku` na roku bez ŻADNEGO wpisu KPIR rzucało
    odmowę `kpir.rok_niekompletny` („Rok 2026 nie ma żadnych wpisów KPIR.") —
    zmierzone na `test_gui_router_bledow.py` jako DWA dodatkowe okna
    błędu przy każdym starcie okna głównego na świeżej bazie."""
    cfg = _cfg(tmp_path)

    assert polecenia.pobierz_miesiace_roku(cfg, conn, ROK, kontekst=kontekst) == []


def test_pobierz_gotowosc_roku_bez_wpisow_nie_rzuca(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    gotowosc = polecenia.pobierz_gotowosc_roku(cfg, conn, ROK, kontekst=kontekst)

    assert gotowosc.miesiace == ()
    assert not gotowosc.mozna_zamknac
    assert gotowosc.powod_niekompletnosci != ""


def test_pobierz_stan_rozliczenia_miesiaca_ma_siedem_krokow(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _wpis_kosztowy(conn, miesiac=f"{ROK}-01")

    stan = polecenia.pobierz_stan_rozliczenia_miesiaca(
        cfg, conn, f"{ROK}-01", kontekst=kontekst
    )

    assert len(stan.kroki) == 7
    assert [k.numer for k in stan.kroki] == [1, 2, 3, 4, 5, 6, 7]


def test_pobierz_gotowosc_roku_gotowy_do_zamkniecia(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _rok_gotowy_do_zamkniecia(conn)

    gotowosc = polecenia.pobierz_gotowosc_roku(cfg, conn, ROK, kontekst=kontekst)

    assert gotowosc.remanent_poczatkowy_obecny
    assert gotowosc.remanent_koncowy_obecny
    assert len(gotowosc.miesiace) == 12
    assert all(zamkniety for _, zamkniety in gotowosc.miesiace)
    assert gotowosc.powod_niekompletnosci == ""
    assert gotowosc.powod_niegotowosci == ""
    assert gotowosc.mozna_zamknac


# --- Remanent ------------------------------------------------


def test_pobierz_gotowosc_roku_bez_remanentow_pola_puste(tmp_path, conn, kontekst):
    """Rok świeży, bez żadnego wpisu — oba remanenty do wpisania, żadna
    blokada kolejności (księga jest pusta, więc Lp. 1 jest wolne)."""
    cfg = _cfg(tmp_path)

    gotowosc = polecenia.pobierz_gotowosc_roku(cfg, conn, ROK, kontekst=kontekst)

    assert not gotowosc.remanent_poczatkowy_obecny
    assert not gotowosc.remanent_koncowy_obecny
    assert gotowosc.remanent_poczatkowy_tekst == ""
    assert gotowosc.remanent_koncowy_tekst == ""
    assert gotowosc.remanent_poczatkowy_blokada == ""


def test_pobierz_gotowosc_roku_z_remanentami_pokazuje_wartosci(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    _rok_gotowy_do_zamkniecia(conn)

    gotowosc = polecenia.pobierz_gotowosc_roku(cfg, conn, ROK, kontekst=kontekst)

    assert gotowosc.remanent_poczatkowy_tekst == "0,00"
    assert gotowosc.remanent_koncowy_tekst == "0,00"


def test_pobierz_gotowosc_roku_wpisy_bez_remanentu_poczatkowego_daje_blokade(
    tmp_path, conn, kontekst
):
    """Wpis kosztowy istnieje, ale remanentu początkowego nikt nie
    zapisał — Lp. 1 jest już zajęte, więc `zapisz_remanent_poczatkowy`
    odmówi. Ekran ma to pokazać PRZED kliknięciem,
    nie jako okno błędu po nim (
    ta sama zasada zastosowana do warunku „wcześniejsze wpisy",
    nie tylko do „rok zamknięty")."""
    cfg = _cfg(tmp_path)
    _wpis_kosztowy(conn, miesiac=f"{ROK}-01")

    gotowosc = polecenia.pobierz_gotowosc_roku(cfg, conn, ROK, kontekst=kontekst)

    assert not gotowosc.remanent_poczatkowy_obecny
    assert gotowosc.remanent_poczatkowy_blokada != ""


def test_zapisz_remanent_poczatkowy_zapisuje_wartosc(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    wynik = polecenia.zapisz_remanent_poczatkowy(
        cfg, conn, ROK, date(ROK, 1, 1), Decimal("45000.00"), kontekst=kontekst
    )

    assert wynik.wpis_id is not None
    assert len(wynik.eksport) > 0
    assert kpir_zamkniecie_roku.wartosc_remanentu(conn, ROK, "poczatkowy") == Decimal(
        "45000.00"
    )


def test_zapisz_remanent_koncowy_zapisuje_wartosc_po_poczatkowym(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )

    wynik = polecenia.zapisz_remanent_koncowy(
        cfg, conn, ROK, date(ROK, 12, 31), Decimal("41250.00"), kontekst=kontekst
    )

    assert wynik.remanent_id is not None
    assert len(wynik.eksport) > 0
    assert kpir_zamkniecie_roku.wartosc_remanentu(conn, ROK, "koncowy") == Decimal(
        "41250.00"
    )


# --- Ekran pełny (przez wątek roboczy) --------------------------------


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=None):
    """Wzorzec z `test_gui_centrum_backup.py`/`test_gui_srodki_trwale.py`:
    dane zakładane PRZED startem wątku, przez osobne, KRÓTKOTRWAŁE
    połączenie zamykane zaraz potem — `WatekBazy` otwiera WŁASNE
    połączenie do tego samego pliku i dwa jednocześnie otwarte
    połączenia do tej samej bazy w trakcie zapisów nie są tu
    sprawdzonym, powtarzanym wzorcem (żaden istniejący test tego
    nie robi), więc `conn_setup` nie zostaje po starcie wątku. Weryfikacja
    stanu PO mutacji otwiera świeże, krótkotrwałe połączenie
    (`db.polacz(sciezka_bazy)`) już po odebraniu sygnału — transakcja
    wątku jest wtedy na pewno zacommitowana."""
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


def _z_dysku(sciezka_bazy, odczyt):
    """Czyta stan bazy ŚWIEŻYM, krótkotrwałym połączeniem — nigdy przez
    `watek.conn`.

    `WatekBazy` jest wyłącznym właścicielem swojego połączenia
    (`gui/watek_bazy.py`: „wywoływane z wątku UI — TYLKO wkłada zadanie
    do kolejki, nigdy nie dotyka `self.conn` bezpośrednio"), otwartego z
    `check_same_thread=False`. Ten wyłączony strażnik jest zgodą na
    JEDEN wątek inny niż tworzący, nie na dwa naraz: gdy wątek testowy
    woła `conn.execute` w tej samej chwili, w której wątek roboczy ma
    na tym połączeniu otwarty własny kursor, moduł `sqlite3` przerywa z
    `InterfaceError: bad parameter or other API misuse`. Właśnie tak
    padały cztery testy tego pliku: `qtbot.waitUntil` odpytywał
    `watek.conn` w pętli dokładnie wtedy, gdy zapis remanentu ruszył
    łańcuch `odswiez`, czyli kilka zleceń wciąż w locie (bieg pełny
    29.08: `1798 passed, 4 failed`, wszystkie cztery tutaj). Wyścig
    zmierzony osobno, poza projektem: dwa wątki na jednym połączeniu z
    `check_same_thread=False` dają w 3 sekundy ~29 tys. wystąpień
    DOKŁADNIE tego wyjątku i żadnego innego typu.

    Osobne połączenie do tego samego pliku jest bezpieczne i jest już
    wzorcem tego pliku (weryfikacje po `watek.wait` niżej): baza
    chodzi w WAL z `busy_timeout` (`core.db.polacz`), a wyłączone
    niejawne transakcje (`isolation_level=None`) sprawiają, że każdy
    odczyt widzi ostatni commit wątku roboczego — czyli dokładnie to,
    o co pyta `waitUntil`."""
    conn = db.polacz(sciezka_bazy)
    try:
        return odczyt(conn)
    finally:
        conn.close()


def test_rok_bez_wpisow_pokazuje_stan_pusty_nie_okno_bledu(
    qtbot, watek_gotowy, pomost_zadan, zapadka_okien_bledu
):
    """Dowód mutacyjny na poziomie ekranu: rok bez wpisów pokazuje
    `PustyStan` zamiast wielkiej pustej tabeli (weryfikacja bram),
    zapadka NIE łapie ani jednego okna błędu (`len(zapadka_okien_bledu) ==
    0`)."""
    cfg, watek, _ = watek_gotowy
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    ekran = EkranZamkniecia(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
    ):
        ekran.odswiez()
    qtbot.wait(50)

    assert ekran._stos_miesiac.currentWidget() is ekran._pusty_stan_miesiac
    assert "nie ma jeszcze żadnych" in ekran._pusty_stan_miesiac.naglowek().lower()
    assert not ekran._przycisk_zamknij_miesiac.isEnabled()
    assert len(zapadka_okien_bledu) == 0


def test_ekran_ma_dokladnie_jeden_przycisk_glowny(qtbot, watek_gotowy):
    """dokładnie JEDEN przycisk na ekranie ma
    `rola="glowny"` — tu „Zamknij rok" (cel ekranu), nie „Zamknij
    miesiąc" (krok pośredni, powtarzany 12x/rok)."""
    cfg, watek, _ = watek_gotowy
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    ekran = EkranZamkniecia(cfg, watek, stan)
    qtbot.addWidget(ekran)

    glowne = [
        p for p in ekran.findChildren(QPushButton) if p.property("rola") == "glowny"
    ]
    assert len(glowne) == 1, (
        f"oczekiwano dokładnie 1 przycisku z rola=glowny, jest {len(glowne)}"
    )
    assert glowne[0] is ekran._przycisk_zamknij_rok


def test_checklist_miesiaca_i_przycisk_gotowy_do_zamkniecia(qtbot, tmp_path, pomost_zadan):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._tabela_miesiac.rowCount() == 7, timeout=5000)

        # Domyślnie wybrany jest ostatni miesiąc roku (grudzień — zwykle
        # otwarty), nie ten z danymi testowymi (styczeń) — przełączamy
        # jawnie na styczeń, gdzie leży wpis kosztowy. `odswiez` wysyła
        # DWA zlecenia naraz (miesiące + gotowość roku), więc "złap
        # PIERWSZY `wynik_gotowy`" bywa sygnałem od tego drugiego, nadal
        # w locie z wcześniejszego odświeżenia — czekamy więc na
        # KONKRETNY stan (miesiąc stycznia załadowany), nie na sam fakt
        # nadejścia jakiejkolwiek odpowiedzi (zmierzone: ta asercja bywała
        # czerwona przy zbiegu w czasie z odpowiedzią `_POL_GOTOWOSC_ROKU`).
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None
            and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )

        assert ekran._selektor_miesiaca.currentText() == f"{ROK}-01"
        assert ekran._przycisk_zamknij_miesiac.isEnabled()
        assert "wszystkie warunki spełnione" in ekran._werdykt_miesiac.text().lower()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zamkniecie_miesiaca_mutuje_i_odswieza(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Kliknięcie „Zamknij miesiąc" -> dialog potwierdzenia (auto-accept)
    -> miesiąc naprawdę zamknięty w bazie po odpowiedzi wątku -> ekran
    SAM wysyła `odswiez` (`_wynik_gotowy`, gałąź `_POL_ZAMKNIJ_MIESIAC`)
    i drugie pobranie stanu miesiąca (`_pokaz_miesiace` -> `_zaladuj_
    stan_miesiaca` dla tego samego, wybranego okresu) pokazuje miesiąc
    już jako zamknięty (sama zgodność bazy nie dowodziła tego —
    dowodzi jej dopiero stan WIDGETU po odświeżeniu)."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()

        # Domyślnie wybrany jest ostatni miesiąc roku (grudzień, bez
        # danych) — przełącz jawnie na styczeń, gdzie leży wpis kosztowy.
        # `odswiez` wysyła DWA zlecenia naraz (miesiące + gotowość
        # roku), więc czekanie na "pierwszy z brzegu `wynik_gotowy`" po
        # kliknięciu bywa złapaniem odpowiedzi na TAMTO drugie zlecenie,
        # nadal w locie — czekamy na konkretny stan, nie na sam fakt
        # nadejścia sygnału (zmierzone: przycisk bywał sprawdzany, zanim
        # jego WŁASNA odpowiedź naprawdę doszła).
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None
            and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )
        qtbot.waitUntil(lambda: ekran._przycisk_zamknij_miesiac.isEnabled(), timeout=5000)

        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieMiesiacaDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

        ekran._przycisk_zamknij_miesiac.click()
        # Czekamy na sam SKUTEK (miesiąc zamknięty w bazie wątku), nie na
        # jeden konkretny sygnał — z tego samego powodu co wyżej: klik
        # rusza łańcuch kilku zleceń (zamknięcie -> `odswiez` -> dwa
        # kolejne), więc "pierwszy sygnał po kliknięciu" nie jest
        # niezawodnym znacznikiem końca.
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie.czy_zamkniety(c, f"{ROK}-01"),
            )
            is True,
            timeout=5000,
        )

        # Odbiorca odświeżenia: ekran sam doszedł do drugiego pobrania
        # stanu TEGO SAMEGO miesiąca i pokazuje go jako zamknięty — nie
        # tylko baza w tle. mutacja, która by to złapała: usunięcie `self.odswiez`
        # z gałęzi `_POL_ZAMKNIJ_MIESIAC` w `_wynik_gotowy` zostawia
        # `ekran._stan_miesiaca.zamkniety` na `False` (ostatni stan
        # sprzed kliknięcia) i `qtbot.waitUntil` niżej kończy się realnym
        # `TimeoutError`.
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None and ekran._stan_miesiaca.zamkniety,
            timeout=5000,
        )
        assert not ekran._przycisk_zamknij_miesiac.isEnabled()
        assert "już zamknięty" in ekran._werdykt_miesiac.text().lower()
    finally:
        watek.zatrzymaj()
        watek.wait()

    # Weryfikacja PO zatrzymaniu wątku (jego połączenie zamknięte) —
    # świeże, krótkotrwałe połączenie zamiast dzielenia jednego w locie.
    conn_kontrolny = db.polacz(sciezka_bazy)
    try:
        assert kpir_zamkniecie.czy_zamkniety(conn_kontrolny, f"{ROK}-01") is True
    finally:
        conn_kontrolny.close()


def test_zamkniecie_roku_mutuje(qtbot, tmp_path, pomost_zadan, monkeypatch):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_do_zamkniecia
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._przycisk_zamknij_rok.isEnabled(), timeout=5000)

        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieRokuDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

        ekran._przycisk_zamknij_rok.click()
        # Skutek, nie sygnał — patrz uzasadnienie w
        # `test_zamkniecie_miesiaca_mutuje_i_odswieza`: klik rusza
        # łańcuch kilku zleceń, więc "pierwszy sygnał po kliknięciu" nie
        # jest niezawodnym końcem operacji.
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.czy_rok_zamkniety(c, ROK),
            )
            is True,
            timeout=5000,
        )
    finally:
        watek.zatrzymaj()
        watek.wait()

    conn_kontrolny = db.polacz(sciezka_bazy)
    try:
        assert kpir_zamkniecie_roku.czy_rok_zamkniety(conn_kontrolny, ROK) is True
    finally:
        conn_kontrolny.close()


# --- Remanent na ekranie --------------------------------------


def test_bramka_remanentow_widoczna_przed_kliknieciem_rok_pusty(
    qtbot, watek_gotowy, pomost_zadan
):
    """Rok świeży: „Wpisz remanent początkowy" jest od razu klikalny,
    „Wpisz remanent końcowy" jest widoczny, ale wyłączony Z POWODEM —
    bramka pokazana PRZED kliknięciem, nie jako okno
    błędu po nim."""
    cfg, watek, sciezka_bazy = watek_gotowy
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    ekran = EkranZamkniecia(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
    ):
        ekran.odswiez()
    qtbot.waitUntil(
        lambda: ekran._przycisk_remanent_poczatkowy.isEnabled(), timeout=5000
    )

    assert not ekran._przycisk_remanent_koncowy.isEnabled()
    assert "brak remanentu początkowego" in (
        ekran._przycisk_remanent_koncowy.toolTip().lower()
    )


def test_bramka_remanentu_poczatkowego_zablokowana_gdy_sa_wczesniejsze_wpisy(
    qtbot, tmp_path, pomost_zadan
):
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._gotowosc_roku is not None, timeout=5000)

        assert not ekran._przycisk_remanent_poczatkowy.isEnabled()
        assert "pozycją nr 1" in ekran._przycisk_remanent_poczatkowy.toolTip()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wpisanie_remanentu_poczatkowego_z_ekranu_mutuje_i_odswieza(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    cfg, watek, sciezka_bazy = watek_gotowy
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    ekran = EkranZamkniecia(cfg, watek, stan)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(
        qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
    ):
        ekran.odswiez()
    qtbot.waitUntil(
        lambda: ekran._przycisk_remanent_poczatkowy.isEnabled(), timeout=5000
    )

    def _exec_wypelniony(self):
        # Dialog już ma jeden wiersz pozycji (dodany w __init__) —
        # wypełniamy GO, zamiast pola `_pole_wartosc`, którego dialog
        # już nie ma (remanent to pozycje spisu z natury, nie
        # sama suma — art. 24 ust. 2 ustawy o PIT). Wołamy
        # `_sprobuj_zatwierdzic` wprost, bo to ona (nie gołe `accept`)
        # zbiera pozycje do `self._pozycje_wynik`.
        tabela = self._tabela_pozycji
        tabela.item(0, ekran_modul._INDEKS_REM_NAZWA).setText("Towar testowy")
        tabela.item(0, ekran_modul._INDEKS_REM_ILOSC).setText("1")
        tabela.item(0, ekran_modul._INDEKS_REM_CENA).setText("45 000,00")
        self._sprobuj_zatwierdzic()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        ekran_modul._RemanentPoczatkowyDialog, "exec", _exec_wypelniony
    )
    monkeypatch.setattr(
        ekran_modul._PotwierdzRemanentDialog,
        "exec",
        lambda self: QDialog.DialogCode.Accepted,
    )
    monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

    ekran._przycisk_remanent_poczatkowy.click()
    # Skutek, nie sygnał — ten sam powód co przy zamknięciu miesiąca/roku:
    # zapis rusza `odswiez`, czyli kolejne zlecenia w locie.
    qtbot.waitUntil(
        lambda: _z_dysku(
            sciezka_bazy,
            lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "poczatkowy"),
        )
        == Decimal("45000.00"),
        timeout=5000,
    )
    qtbot.waitUntil(
        lambda: ekran._gotowosc_roku is not None
        and ekran._gotowosc_roku.remanent_poczatkowy_obecny,
        timeout=5000,
    )
    assert not ekran._przycisk_remanent_poczatkowy.isEnabled()
    assert ekran._przycisk_remanent_koncowy.isEnabled()


def test_wpisanie_remanentu_koncowego_z_ekranu_mutuje_i_odswieza(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """: analogicznie do `..._poczatkowego...` wyżej — sama wartość w
    bazie nie dowodzi, że ekran SAM odświeżył `_gotowosc_roku` (gałąź
    `_POL_REMANENT_KONCOWY` w `_wynik_gotowy` -> `self.odswiez`).
    Wcześniejsza wersja tego testu kończyła się na wartości w bazie —
    kopia testu „początkowego" zgubiła przy przeróbce dokładnie te dwie
    asercje o widgetach, które tamten ma."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: kpir_model.zapisz_remanent_poczatkowy(
            conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
        ),
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(
            lambda: ekran._przycisk_remanent_koncowy.isEnabled(), timeout=5000
        )

        def _exec_wypelniony(self):
            # Patrz komentarz w teście remanentu początkowego wyżej —
            # ten sam powód, ten sam wzorzec.
            tabela = self._tabela_pozycji
            tabela.item(0, ekran_modul._INDEKS_REM_NAZWA).setText("Towar testowy")
            tabela.item(0, ekran_modul._INDEKS_REM_ILOSC).setText("1")
            tabela.item(0, ekran_modul._INDEKS_REM_CENA).setText("41 250,00")
            self._sprobuj_zatwierdzic()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(
            ekran_modul._RemanentKoncowyDialog, "exec", _exec_wypelniony
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzRemanentDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

        ekran._przycisk_remanent_koncowy.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "koncowy"),
            )
            == Decimal("41250.00"),
            timeout=5000,
        )
        # Odbiorca odświeżenia: mutacja, która by to złapała: usunięcie
        # `self.odswiez` z gałęzi `_POL_REMANENT_KONCOWY` zostawia
        # `ekran._gotowosc_roku.remanent_koncowy_obecny` na `False`
        # (ostatni stan sprzed zapisu) i `qtbot.waitUntil` niżej kończy
        # się realnym `TimeoutError`.
        qtbot.waitUntil(
            lambda: ekran._gotowosc_roku is not None
            and ekran._gotowosc_roku.remanent_koncowy_obecny,
            timeout=5000,
        )
        assert not ekran._przycisk_remanent_koncowy.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_remanent_koncowy_z_pozycji_ekranu_daje_poprawny_dochod_roczny_po_zamknieciu(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dowód od strony właściciela, nie że wiersz trafił do
    tabeli: pozycje wpisane PRZEZ EKRAN muszą przełożyć się na poprawną
    korektę remanentową w dochodzie rocznym zapieczętowanym przy
    zamknięciu roku (art. 24 ust. 2 ustawy o PIT) — `zamknij_rok`
    liczy `dochod_roczny` z tej samej wartości, którą właśnie zapisał
    ekran (`kpir.zamkniecie_roku.zamknij_rok` woła `dochod_roczny`
    wprost, patrz jej treść).

    Rachunek: przychód 0, koszt z `_wpis_kosztowy` w styczniu — wg
    `suma_kosztow_rok` (PUŁAPKA kol. 16: kol. 12 i kol. 13 wchodzą
    OSOBNO obok kol. 16, patrz jej docstring) to kol12(100) + kol13(0)
    + kol16(100) = 200, remanent początkowy 0 (fixture), remanent
    końcowy 500 zł z JEDNEJ pozycji wpisanej w tabeli ekranu
    (1 szt. × 500,00 zł). Dochód = 0 - 200 + (500 - 0) = 300."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_bez_remanentu_koncowego
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(
            lambda: ekran._przycisk_remanent_koncowy.isEnabled(), timeout=5000
        )

        def _exec_z_pozycja(self):
            tabela = self._tabela_pozycji
            tabela.item(0, ekran_modul._INDEKS_REM_NAZWA).setText("Materiały biurowe")
            tabela.item(0, ekran_modul._INDEKS_REM_ILOSC).setText("1")
            tabela.item(0, ekran_modul._INDEKS_REM_CENA).setText("500,00")
            self._sprobuj_zatwierdzic()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(
            ekran_modul._RemanentKoncowyDialog, "exec", _exec_z_pozycja
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzRemanentDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

        ekran._przycisk_remanent_koncowy.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "koncowy"),
            )
            == Decimal("500.00"),
            timeout=5000,
        )
        qtbot.waitUntil(
            lambda: ekran._gotowosc_roku is not None
            and ekran._gotowosc_roku.remanent_koncowy_obecny,
            timeout=5000,
        )

        # Rok teraz kompletny — zamykamy go PRZEZ EKRAN (ten sam wzorzec
        # co `test_zamkniecie_roku_mutuje`), żeby zweryfikować pieczęć
        # (`zamkniecie_roku.dochod_roczny`), nie tylko wartość remanentu.
        qtbot.waitUntil(lambda: ekran._przycisk_zamknij_rok.isEnabled(), timeout=5000)
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieRokuDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        ekran._przycisk_zamknij_rok.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.czy_rok_zamkniety(c, ROK),
            )
            is True,
            timeout=5000,
        )
    finally:
        watek.zatrzymaj()
        watek.wait()

    conn_kontrolny = db.polacz(sciezka_bazy)
    try:
        dochod_zapieczetowany = conn_kontrolny.execute(
            "SELECT dochod_roczny FROM zamkniecie_roku WHERE rok = ?", (ROK,)
        ).fetchone()[0]
        # 300.00, nie 400.00: `_wpis_kosztowy` ustawia kol16_razem_wydatki=100
        # OBOK kol12_zakup_towarow=100, a `suma_kosztow_rok` liczy je jako
        # OSOBNE składniki (PUŁAPKA kol. 16 — patrz jej własny docstring:
        # kol. 12 i kol. 13 wchodzą do kosztów obok kol. 16, która powinna
        # nosić tylko kol. 14+15) — więc koszt tego wpisu w rachunku
        # dochodu to 200, nie 100. Sprawdzone uruchomieniem, nie liczone
        # z głowy: pierwsza wersja tego testu zakładała 400.00 i padła.
        assert Decimal(dochod_zapieczetowany) == Decimal("300.00")
    finally:
        conn_kontrolny.close()


def test_remanent_koncowy_spis_pusty_z_ekranu_daje_poprawny_dochod_roczny_po_zamknieciu(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Drugi dowód od strony właściciela — deklaracja pustego spisu
    (`_pole_spis_pusty`), bo to jest przypadek usługodawcy
    bez towarów na stanie, dla którego remanent (2026-07-14) to
    właśnie spis zerowy bez pozycji. `[]` musi walidować się TAK SAMO
    jak lista niepusta (patrz `kpir.model.zapisz_pozycje_remanentu`) —
    zero składników sumuje się do zera i zgadza z zadeklarowaną
    wartością 0.

    Rachunek: przychód 0, koszt z `_wpis_kosztowy` — patrz „PUŁAPKA
    kol. 16” w docstringu testu z pozycjami wyżej — 200, remanent
    początkowy 0, remanent końcowy 0 (spis pusty) → dochód =
    0 - 200 + (0 - 0) = -200."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_bez_remanentu_koncowego
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(
            lambda: ekran._przycisk_remanent_koncowy.isEnabled(), timeout=5000
        )

        def _exec_spis_pusty(self):
            self._pole_spis_pusty.setChecked(True)
            self._sprobuj_zatwierdzic()
            # Wynik dialogu, nie stała: odmowa walidacji nie może się tu zamienić w przyjęcie.
            return self.result()

        monkeypatch.setattr(
            ekran_modul._RemanentKoncowyDialog, "exec", _exec_spis_pusty
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzRemanentDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

        ekran._przycisk_remanent_koncowy.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "koncowy"),
            )
            == Decimal("0.00"),
            timeout=5000,
        )
        qtbot.waitUntil(
            lambda: ekran._gotowosc_roku is not None
            and ekran._gotowosc_roku.remanent_koncowy_obecny,
            timeout=5000,
        )

        qtbot.waitUntil(lambda: ekran._przycisk_zamknij_rok.isEnabled(), timeout=5000)
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieRokuDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )
        ekran._przycisk_zamknij_rok.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.czy_rok_zamkniety(c, ROK),
            )
            is True,
            timeout=5000,
        )
    finally:
        watek.zatrzymaj()
        watek.wait()

    conn_kontrolny = db.polacz(sciezka_bazy)
    try:
        dochod_zapieczetowany = conn_kontrolny.execute(
            "SELECT dochod_roczny FROM zamkniecie_roku WHERE rok = ?", (ROK,)
        ).fetchone()[0]
        # -200.00: ten sam efekt kol. 16 co w teście z pozycjami wyżej
        # (koszt 200, nie 100) — patrz jego komentarz przy tej samej
        # asercji dla pełnego wyjaśnienia.
        assert Decimal(dochod_zapieczetowany) == Decimal("-200.00")
    finally:
        conn_kontrolny.close()


# --- Furtka "mimo ostrzeżeń": uzasadnienie wymagane -------------------


def test_zamknij_mimo_ostrzezen_odmawia_pustego_uzasadnienia(qtbot):
    """`ZamknijMimoOstrzezenDialog._sprobuj_zatwierdzic` (wzorem
    `dialogi_proby_ksef.ZapiszStanRecznieDialog`) nie zamyka dialogu
    przez OK, dopóki pole uzasadnienia jest puste — furtka bez
    zapisanego powodu byłaby wyłączoną bramką, nie furtką."""
    from eliczydlo.uslugi.rozliczenie import Problem

    problem = Problem(
        kod="mozliwy_duplikat",
        krok=1,
        priorytet="Wysoki",
        numer_dokumentu="F/1",
        opis="Możliwy duplikat dokumentu F/1.",
        etykieta_akcji="Porównaj",
        cel_nawigacji="Faktury zakupu",
        blokuje_zamkniecie=True,
        blokuje_wysylke=False,
        obchodzalna=True,
        rozwiazanie="Sprawdź ręcznie, czy to duplikat.",
    )
    dialog = ekran_modul.ZamknijMimoOstrzezenDialog(f"{ROK}-01", (problem,))

    dialog._sprobuj_zatwierdzic()
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog._pole_uzasadnienie.setPlainText("Sprawdziłem oba dokumenty — to nie duplikat.")
    dialog._sprobuj_zatwierdzic()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.uzasadnienie() == "Sprawdziłem oba dokumenty — to nie duplikat."


# ---: zamknięcie nie idzie za nieaktualnym stanem -----------------


def test_zamknij_miesiac_odmawia_gdy_stan_nie_zgadza_sie_z_selektorem(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """Dowód mutacyjny, zbudowany od strony właściciela, nie przez
    podstawienie `_stan_miesiaca`.

    `pobierz_miesiace_roku` zwraca wszystkie dwanaście miesięcy roku
    (zmierzone tu: `count == 12` na świeżej bazie z choćby jednym
    wpisem), więc `_pokaz_miesiace` zawsze wybiera GRUDZIEŃ jako
    domyślny (`miesiace[-1]`) — grudzień musi więc mieć własny wpis
    kosztowy, inaczej nie byłby zamykalny i przycisk nigdy by się nie
    włączył na jego danych.

    `odswiez` wysyła NARAZ `_POL_MIESIACE_ROKU` i `_POL_GOTOWOSC_ROKU`.
    Odpowiedź na pierwsze z nich (`_pokaz_miesiace`) sama w sobie od razu
    wysyła zapytanie o stan grudnia i z powrotem BLOKUJE selektor, więc
    między tymi dwoma liniami nie ma okna na prawdziwe kliknięcie (Qt nie
    oddaje sterowania w trakcie jednego synchronicznego slotu). Oddaje je
    dopiero odpowiedź na DRUGIE zlecenie (`_pokaz_gotowosc_roku`), która
    kończy się samym `_ustaw_zajety(False)` — TU selektor wraca do stanu
    klikalnego, a zapytanie o stan grudnia wciąż jest w locie
    (zablokowane na `zdarzenie_grudzien` poniżej, żeby test złapał to
    okno na pewno, nie na szczęście w wyścigu wątków). Właściciel klika
    wtedy styczeń — prawdziwe `setCurrentText` na już włączonym
    widżecie. Gdy odpowiedź o grudniu w końcu nadchodzi, `_stan_miesiaca`
    zostaje ustawiony na grudzień, a selektor pokazuje styczeń:
    rozbieżność skonstruowana przez kolejkę WatekBazy, nie przez atrapę.

    Bez naprawy przycisk „Zamknij miesiąc" włącza się na tej
    rozbieżności (dane grudnia mówią „można"), a kliknięcie zamyka
    grudzień — miesiąc, którego selektor w ogóle nie pokazuje. Z naprawą
    `_zamknij_miesiac` odmawia i o `polecenia.zamknij_miesiac` nie pyta
    w ogóle."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot,
        pomost_zadan,
        tmp_path,
        lambda conn: (
            _wpis_kosztowy(conn, miesiac=f"{ROK}-01"),
            _wpis_kosztowy(conn, miesiac=f"{ROK}-12"),
        ),
    )
    try:
        zdarzenie_gotowosc_roku = threading.Event()
        zdarzenie_grudzien = threading.Event()
        zdarzenie_styczen = threading.Event()
        oryginalny_pobierz_gotowosc = polecenia.pobierz_gotowosc_roku
        oryginalny_pobierz_stan = polecenia.pobierz_stan_rozliczenia_miesiaca
        oryginalny_zamknij = polecenia.zamknij_miesiac

        def opozniona_gotowosc_roku(cfg, conn, rok, *, kontekst):
            zdarzenie_gotowosc_roku.wait(timeout=5)
            return oryginalny_pobierz_gotowosc(cfg, conn, rok, kontekst=kontekst)

        def opozniony_stan_miesiaca(cfg, conn, okres, *, kontekst):
            if okres == f"{ROK}-12":
                zdarzenie_grudzien.wait(timeout=5)
            elif okres == f"{ROK}-01":
                # Odpowiedź o styczniu (wysłana kliknięciem selektora
                # niżej) musi poczekać, aż test zdąży zaobserwować i
                # wykorzystać rozbieżność — inaczej samonaprawiający się
                # „przebłysk" nadpisałby stan grudnia
                # stanem stycznia, zanim `_zamknij_miesiac` w ogóle
                # zostanie wywołane, i test nie dowodziłby niczego.
                zdarzenie_styczen.wait(timeout=5)
            return oryginalny_pobierz_stan(cfg, conn, okres, kontekst=kontekst)

        wywolania_zamkniecia: list[str] = []

        def szpieg_zamknij_miesiac(cfg, conn, okres, *, kontekst, **kwargs):
            wywolania_zamkniecia.append(okres)
            return oryginalny_zamknij(cfg, conn, okres, kontekst=kontekst, **kwargs)

        monkeypatch.setattr(polecenia, "pobierz_gotowosc_roku", opozniona_gotowosc_roku)
        monkeypatch.setattr(
            polecenia, "pobierz_stan_rozliczenia_miesiaca", opozniony_stan_miesiaca
        )
        monkeypatch.setattr(polecenia, "zamknij_miesiac", szpieg_zamknij_miesiac)

        wolania_ostrzezenia: list[tuple] = []
        monkeypatch.setattr(
            ekran_modul.QMessageBox,
            "warning",
            lambda *a, **k: wolania_ostrzezenia.append(a),
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieMiesiacaDialog,
            "exec",
            lambda self: QDialog.DialogCode.Accepted,
        )

        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")

        # Domyślny jest ostatni skończony miesiąc, więc grudzień wybiera ekran oglądany w styczniu.
        class _StyczenPoRoku(date):
            @classmethod
            def today(cls) -> date:
                return date(ROK + 1, 1, 10)

        monkeypatch.setattr(ekran_modul, "date", _StyczenPoRoku)
        # Grudzień jest w toku według zegara usługi (`_miesiac_trwa`), więc zegar przesuwamy też tam.
        monkeypatch.setattr(uslugi_rozliczenie, "_dzis", lambda: date(ROK + 1, 1, 10))
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        ekran.odswiez()

        # `_pokaz_miesiace` już przebiegła: selektor ma dwanaście
        # miesięcy i jest zablokowany — zapytanie o grudzień (docelowy,
        # zawsze ostatni z listy) wisi na `zdarzenie_grudzien`.
        qtbot.waitUntil(
            lambda: ekran._selektor_miesiaca.count() == 12
            and not ekran._selektor_miesiaca.isEnabled(),
            timeout=5000,
        )
        assert ekran._selektor_miesiaca.currentText() == f"{ROK}-12"

        # Odpowiedź na gotowość roku odblokowuje selektor — TU jest
        # prawdziwe okno kliknięcia, opisane w docstringu wyżej.
        zdarzenie_gotowosc_roku.set()
        qtbot.waitUntil(
            lambda: ekran._selektor_miesiaca.isEnabled(), timeout=5000
        )

        # Właściciel klika styczeń, zanim zapytanie o grudzień wróciło.
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")

        # Puszczamy odpowiedź o grudniu — `_stan_miesiaca` zostanie
        # ustawiony na grudzień, a selektor w tym momencie pokazuje
        # styczeń.
        zdarzenie_grudzien.set()
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None
            and ekran._stan_miesiaca.okres == f"{ROK}-12",
            timeout=5000,
        )

        # Rozbieżność skonstruowana — dowód, nie założenie.
        assert ekran._selektor_miesiaca.currentText() == f"{ROK}-01"
        assert ekran._stan_miesiaca.okres == f"{ROK}-12"
        assert ekran._przycisk_zamknij_miesiac.isEnabled()

        ekran._przycisk_zamknij_miesiac.click()
        # Stan stycznia wraca dopiero teraz. Znacznik idzie do kolejki ZA zleceniem zamknięcia, które
        # klik mógł dopisać: gdy wątek go obsłuży, wszystko zlecone kliknięciem już się wykonało.
        zdarzenie_styczen.set()
        zdarzenie_kolejka_oproznona = threading.Event()

        def _znacznik_kolejki(cfg, conn, *, kontekst):
            zdarzenie_kolejka_oproznona.set()

        watek.wykonaj("test_znacznik_kolejki", _znacznik_kolejki, opis="test")
        qtbot.waitUntil(zdarzenie_kolejka_oproznona.is_set, timeout=5000)

        assert wywolania_zamkniecia == []
        assert len(wolania_ostrzezenia) == 1
        assert (
            _z_dysku(
                sciezka_bazy, lambda c: kpir_zamkniecie.czy_zamkniety(c, f"{ROK}-12")
            )
            is False
        )
        assert (
            _z_dysku(
                sciezka_bazy, lambda c: kpir_zamkniecie.czy_zamkniety(c, f"{ROK}-01")
            )
            is False
        )
    finally:
        # Odpowiedź o styczniu (zablokowana wyżej) nie jest już potrzebna
        # dowodowi — puszczamy ją, żeby wątek nie czekał do własnego
        # `timeout=5` przed zatrzymaniem.
        zdarzenie_styczen.set()
        watek.zatrzymaj()
        watek.wait()


# --- Furtka „Zamknij mimo ostrzeżeń” i wpis remanentu z pustym spisem --------


def _problem_do_furtki(*, obchodzalna: bool) -> Problem:
    """Blokada zamknięcia. Obchodzalna to miękki duplikat (program podejrzewa, nie wie);
    nieobchodzalna to otwarta próba wysyłki (program wie, że czegoś nie wie)."""
    if obchodzalna:
        return Problem(
            kod="mozliwy_duplikat",
            krok=1,
            priorytet="Wysoki",
            numer_dokumentu="F/1",
            opis="Możliwy duplikat dokumentu F/1.",
            etykieta_akcji="Porównaj",
            cel_nawigacji="Faktury zakupu",
            blokuje_zamkniecie=True,
            blokuje_wysylke=False,
            obchodzalna=True,
            rozwiazanie="Sprawdź ręcznie, czy to duplikat.",
        )
    return Problem(
        kod="proba_wysylki_otwarta",
        krok=5,
        priorytet="Wysoki",
        numer_dokumentu="",
        opis="Próba wysyłki JPK bez rozstrzygnięcia.",
        etykieta_akcji="Rozstrzygnij",
        cel_nawigacji="Wysyłka",
        blokuje_zamkniecie=True,
        blokuje_wysylke=True,
        obchodzalna=False,
        rozwiazanie="Rozstrzygnij próbę wysyłki na ekranie Wysyłki.",
    )


def _stan_z_blokadami(okres: str, problemy: tuple[Problem, ...]) -> StanRozliczenia:
    """Miesiąc, którego zamknięcie odmawia z podanymi blokadami; pola bez znaczenia dla furtki neutralne."""
    return StanRozliczenia(
        okres=okres,
        kroki=(),
        problemy=problemy,
        braki_konfiguracji=(),
        niedostepne_sprawdzenia=(),
        zamkniety=False,
        poza_zakresem_ksiegi=False,
        mozna_zamknac=False,
        powod_odmowy_zamkniecia="Są blokady zamknięcia.",
    )


def test_furtka_mimo_ostrzezen_widoczna_tylko_gdy_wszystkie_blokady_obchodzalne(
    qtbot, tmp_path, pomost_zadan
):
    """C103#10: furtka pokazuje się, gdy wszystkie blokady są obchodzalne, a chowa się, gdy
    choć jedna nie jest. Predykat `furtka_widoczna` czyta tylko `problemy` i flagi stanu, więc
    stan podstawiony na ekran daje dokładnie te same wejścia co prawdziwy miesiąc z blokadą.
    Ręcznie: dwie blokady, z których jedna nieobchodzalna, dają zero furtek."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None
            and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )

        ekran._stan_miesiaca = _stan_z_blokadami(
            f"{ROK}-01", (_problem_do_furtki(obchodzalna=True),)
        )
        ekran._ustaw_stan_przyciskow()
        assert not ekran._przycisk_mimo_ostrzezen.isHidden()
        assert ekran._przycisk_mimo_ostrzezen.isEnabled()

        ekran._stan_miesiaca = _stan_z_blokadami(
            f"{ROK}-01",
            (_problem_do_furtki(obchodzalna=True), _problem_do_furtki(obchodzalna=False)),
        )
        ekran._ustaw_stan_przyciskow()
        assert ekran._przycisk_mimo_ostrzezen.isHidden()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_furtka_mimo_ostrzezen_przekazuje_flage_i_uzasadnienie_do_zamkniecia(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """C103#10: klik „Zamknij mimo ostrzeżeń…” zamyka miesiąc z flagą obejścia i uzasadnieniem
    przepisanym z dialogu. Dialog zastępuje auto-odpowiedź z tekstem, a `polecenia.zamknij_miesiac`
    jest szpiegowany: bez `mimo_ostrzezen=True` albo bez uzasadnienia asercja padnie.
    Ręcznie: uzasadnienie wpisane w dialogu wraca do domeny bez zmian, miesiąc ma zapis w bazie."""
    uzasadnienie = "Sprawdziłem oba dokumenty — to nie duplikat."
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None
            and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )

        ekran._stan_miesiaca = _stan_z_blokadami(
            f"{ROK}-01", (_problem_do_furtki(obchodzalna=True),)
        )
        ekran._ustaw_stan_przyciskow()

        def _exec_z_uzasadnieniem(self):
            self._pole_uzasadnienie.setPlainText(uzasadnienie)
            self._sprobuj_zatwierdzic()
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(ekran_modul.ZamknijMimoOstrzezenDialog, "exec", _exec_z_uzasadnieniem)

        wywolania: list[tuple[str, dict]] = []
        oryginalny_zamknij = polecenia.zamknij_miesiac

        def szpieg_zamknij_miesiac(cfg, conn, okres, *, kontekst, **kwargs):
            wywolania.append((okres, kwargs))
            return oryginalny_zamknij(cfg, conn, okres, kontekst=kontekst, **kwargs)

        monkeypatch.setattr(polecenia, "zamknij_miesiac", szpieg_zamknij_miesiac)
        bledy: list[tuple] = []
        monkeypatch.setattr(ekran_modul, "pokaz_blad_domenowy", lambda *a, **k: bledy.append(a))
        monkeypatch.setattr(ekran_modul.QMessageBox, "information", lambda *a, **k: None)

        ekran._przycisk_mimo_ostrzezen.click()
        qtbot.waitUntil(
            lambda: _z_dysku(
                sciezka_bazy, lambda c: kpir_zamkniecie.czy_zamkniety(c, f"{ROK}-01")
            )
            is True,
            timeout=5000,
        )
    finally:
        watek.zatrzymaj()
        watek.wait()

    assert bledy == []
    assert len(wywolania) == 1
    okres, kwargs = wywolania[0]
    assert okres == f"{ROK}-01"
    assert kwargs["mimo_ostrzezen"] is True
    assert kwargs["uzasadnienie"] == uzasadnienie


def test_nowy_wiersz_spisu_bez_ceny_nie_zapisuje_zera(qtbot):
    """C102#5: nowy wiersz ma puste ilość i cenę, więc sama nazwa to odmowa, a nie pozycja
    „1 szt. × 0,00 zł”. Ręcznie: brak kwoty to brak kwoty, nie zero; zapis ma się nie udać."""
    okno = ekran_modul._RemanentKoncowyDialog(ROK)
    qtbot.addWidget(okno)
    okno._tabela_pozycji.item(0, ekran_modul._INDEKS_REM_NAZWA).setText("Materiały biurowe")

    with pytest.raises(NieprawidloweDaneError) as blad:
        ekran_modul._zbierz_spis_remanentu(okno._tabela_pozycji, spis_pusty=False)
    assert blad.value.kod == "kwoty.nieprawidlowa_kwota"


def test_spis_pusty_przy_wpisanej_pozycji_odmawia_zamiast_zapisac_zero(qtbot, monkeypatch):
    """C102#3: zaznaczenie „spis pusty” przy wpisanej pozycji nie kończy się cichym zapisem 0 zł.
    Ręcznie: 1 szt. × 5000,00 zł = 5000,00 zł; remanent zapisany jako 0 zł byłby błędny o tę kwotę."""
    okno = ekran_modul._RemanentKoncowyDialog(ROK)
    qtbot.addWidget(okno)
    tabela = okno._tabela_pozycji
    tabela.item(0, ekran_modul._INDEKS_REM_NAZWA).setText("Materiały biurowe")
    tabela.item(0, ekran_modul._INDEKS_REM_ILOSC).setText("1")
    tabela.item(0, ekran_modul._INDEKS_REM_CENA).setText("5000,00")
    okno._pole_spis_pusty.setChecked(True)

    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))
    okno._sprobuj_zatwierdzic()

    assert okno.result() != QDialog.DialogCode.Accepted
    assert [a[1] for a in ostrzezenia] == ["Brak pozycji"]


def test_spis_pusty_bez_pozycji_zatwierdza_pusta_liste(qtbot):
    okno = ekran_modul._RemanentKoncowyDialog(ROK)
    qtbot.addWidget(okno)
    okno._pole_spis_pusty.setChecked(True)

    okno._sprobuj_zatwierdzic()

    assert okno.result() == QDialog.DialogCode.Accepted
    assert okno.pozycje() == []


def _cfg_spolki(tmp_path) -> Konfiguracja:
    cfg = _cfg(tmp_path)
    cfg.dane_surowe["firma"]["forma_prawna"] = "sp_zoo"
    return cfg


def test_sekcje_kpir_chowane_dla_jdg_a_okres_ukryty(qtbot, tmp_path, watek_gotowy):
    """C102#8: JDG ma sekcje miesiąca i roku (KPiR) widoczne, a sekcja okresu obrotowego jest ukryta.

    Jeden ekran na jednym wątku: `EkranZamkniecia` rejestruje swoje id w `router_bledow` w konstruktorze,
    więc dwa ekrany na tym samym wątku dzieliłyby id (`ValueError`). Ekran spółki ma osobny test."""
    _, watek, _ = watek_gotowy
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    ekran_jdg = EkranZamkniecia(_cfg(tmp_path), watek, stan)
    qtbot.addWidget(ekran_jdg)

    assert ekran_jdg._etykieta_miesiac.parentWidget().isHidden() is False
    assert ekran_jdg._sekcja_ksiegi.isHidden() is True


def test_sekcje_kpir_chowane_dla_spolki_a_okres_pokazany(qtbot, tmp_path, watek_gotowy):
    """C102#8: spółka z o.o. nie dostaje sekcji miesiąca i roku (KPiR). Bez tego przycisk remanentu
    początkowego jest aktywny, a odmowa `wymagaj_ksiege_podatkowej` przychodzi dopiero po wpisaniu spisu
    i potwierdzeniu. Sekcja okresu obrotowego jest pokazana. Ekran JDG ma osobny test (jeden ekran na wątek)."""
    _, watek, _ = watek_gotowy
    stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
    ekran_spolka = EkranZamkniecia(_cfg_spolki(tmp_path), watek, stan)
    qtbot.addWidget(ekran_spolka)

    assert ekran_spolka._etykieta_miesiac.parentWidget().isHidden() is True
    assert ekran_spolka._sekcja_ksiegi.isHidden() is False


def test_wynik_remanentu_poczatkowego_pokazuje_niezgodnosc_ciaglosci(
    qtbot, monkeypatch, watek_gotowy
):
    """C102#6: po zapisie remanentu okno ma powiedzieć, że początkowy nie zgadza się z końcowym roku
    poprzedniego, tak jak wiersz poleceń. Ręcznie: początkowy 2026 = 4000,00 zł, końcowy 2025 =
    40000,00 zł, różnica 4000,00 − 40000,00 = −36000,00 zł."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2])
    )
    wynik = SimpleNamespace(
        wpis_id=1,
        eksport=[],
        ciaglosc=kpir_model.CiaglaoscRemanentow(
            stan="niezgodne",
            rok=ROK,
            rok_poprzedni=ROK - 1,
            remanent_poczatkowy=Decimal("4000.00"),
            remanent_koncowy_poprzedni=Decimal("40000.00"),
            roznica=Decimal("-36000.00"),
        ),
    )

    ekran._pokaz_wynik_remanentu_poczatkowego(wynik)

    assert len(komunikaty) == 1
    assert "NIE zgadza się" in komunikaty[0]
    assert "(4000.00 zł)" in komunikaty[0]
    assert "(40000.00 zł)" in komunikaty[0]
    assert "różnica -36000.00 zł" in komunikaty[0]


def _oproznij_kolejke(qtbot, pomost_zadan, watek) -> None:
    """Znacznik na końcu kolejki `WatekBazy` (FIFO): jego wynik przychodzi po wszystkich zleceniach
    wrzuconych wcześniej, więc po nim stan bazy jest już ostateczny. Ekran nie ma gałęzi dla obcego
    identyfikatora, więc odpowiedź znacznika nic nie pokazuje."""

    def _nic(cfg, conn, *, kontekst):
        return None

    with pomost_zadan.czekaj_na(qtbot, "znacznik_kolejki", timeout=5000):
        watek.wykonaj("znacznik_kolejki", _nic)


def test_pusty_formularz_bez_deklaracji_nie_otwiera_potwierdzenia(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """C305#4: formularz remanentu końcowego bez pozycji i bez zaznaczonego „spis pusty” odmawia
    („Brak pozycji”), więc potwierdzenie się nie otwiera i nic nie idzie do zapisu. Ręcznie: 0 pozycji,
    0,00 zł; zerowy remanent zapisany jako jawnie pusty spis to nieodwracalna pomyłka.

    MUTACJA: usunięcie `if not pozycje: raise` w `klienci.formularze_remanentu.zbierz_spis` — ten test
    czerwienieje (potwierdzenie się pokazuje)."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_bez_remanentu_koncowego
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._przycisk_remanent_koncowy.isEnabled(), timeout=5000)

        def _exec_bez_wpisu(self):
            self._sprobuj_zatwierdzic()
            return self.result()

        ostrzezenia: list[tuple] = []
        pokazane: list[QDialog] = []
        monkeypatch.setattr(ekran_modul._RemanentKoncowyDialog, "exec", _exec_bez_wpisu)
        monkeypatch.setattr(
            ekran_modul._PotwierdzRemanentDialog,
            "exec",
            lambda self: pokazane.append(self) or QDialog.DialogCode.Accepted,
        )
        monkeypatch.setattr(
            ekran_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a)
        )

        ekran._przycisk_remanent_koncowy.click()
        _oproznij_kolejke(qtbot, pomost_zadan, watek)

        assert [a[1] for a in ostrzezenia] == ["Brak pozycji"]
        assert pokazane == []
        assert (
            _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "koncowy"),
            )
            is None
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowana_furtka_mimo_ostrzezen_nic_nie_zamyka(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """C305#3: „Anuluj” w dialogu uzasadnienia furtki „Zamknij mimo ostrzeżeń” nie zamyka miesiąca i nie
    wysyła zlecenia. Ręcznie: jeden wpis w styczniu, jedna blokada obchodzalna; po anulowaniu zero zamknięć.

    MUTACJA: usunięcie `if dialog.exec() != Accepted: return` w `_zamknij_miesiac_mimo_ostrzezen`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )
        ekran._stan_miesiaca = _stan_z_blokadami(
            f"{ROK}-01", (_problem_do_furtki(obchodzalna=True),)
        )
        ekran._ustaw_stan_przyciskow()

        pokazane: list[QDialog] = []
        monkeypatch.setattr(
            ekran_modul.ZamknijMimoOstrzezenDialog,
            "exec",
            lambda self: pokazane.append(self) or QDialog.DialogCode.Rejected,
        )
        wywolania: list[tuple] = []
        monkeypatch.setattr(polecenia, "zamknij_miesiac", lambda *a, **k: wywolania.append(a))

        ekran._przycisk_mimo_ostrzezen.click()
        _oproznij_kolejke(qtbot, pomost_zadan, watek)

        assert len(pokazane) == 1
        assert wywolania == []
        assert (
            _z_dysku(sciezka_bazy, lambda c: kpir_zamkniecie.czy_zamkniety(c, f"{ROK}-01"))
            is False
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_furtka_mimo_ostrzezen_odmawia_gdy_stan_nie_zgadza_sie_z_selektorem(
    qtbot, tmp_path, pomost_zadan, monkeypatch
):
    """C305#3: rozjazd selektora na ścieżce furtki. Wybrany jest styczeń, a w ekranie wisi stan grudnia:
    strażnik `_stan_zgodny_z_selektorem` ostrzega i nie otwiera dialogu ani zlecenia. Ręcznie: bez strażnika
    zamknięty byłby grudzień, którego selektor nie pokazuje.

    MUTACJA: usunięcie `if not self._stan_zgodny_z_selektorem(stan): return` z `_zamknij_miesiac_mimo_ostrzezen`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )
        ekran._stan_miesiaca = _stan_z_blokadami(
            f"{ROK}-12", (_problem_do_furtki(obchodzalna=True),)
        )
        ekran._ustaw_stan_przyciskow()

        ostrzezenia: list[tuple] = []
        monkeypatch.setattr(
            ekran_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a)
        )
        pokazane: list[QDialog] = []
        monkeypatch.setattr(
            ekran_modul.ZamknijMimoOstrzezenDialog,
            "exec",
            lambda self: pokazane.append(self) or QDialog.DialogCode.Accepted,
        )
        wywolania: list[tuple] = []
        monkeypatch.setattr(polecenia, "zamknij_miesiac", lambda *a, **k: wywolania.append(a))

        ekran._przycisk_mimo_ostrzezen.click()
        _oproznij_kolejke(qtbot, pomost_zadan, watek)

        assert [a[1] for a in ostrzezenia] == ["Dane nieaktualne"]
        assert pokazane == []
        assert wywolania == []
    finally:
        watek.zatrzymaj()
        watek.wait()


def _zatwierdz_jedna_pozycje(self):
    """Formularz remanentu z jedną pozycją (1 szt. × 45 000,00 zł) zatwierdzony tak jak przez właściciela."""
    tabela = self._tabela_pozycji
    tabela.item(0, ekran_modul._INDEKS_REM_NAZWA).setText("Towar testowy")
    tabela.item(0, ekran_modul._INDEKS_REM_ILOSC).setText("1")
    tabela.item(0, ekran_modul._INDEKS_REM_CENA).setText("45 000,00")
    self._sprobuj_zatwierdzic()
    return self.result()


def test_anulowane_zamkniecie_miesiaca_nic_nie_zamyka(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """C305#2: „Anuluj” w potwierdzeniu zamknięcia miesiąca nie zamyka miesiąca i nie wysyła zlecenia.
    Ręcznie: jeden wpis w styczniu; po anulowaniu zero zamkniętych miesięcy w bazie.

    MUTACJA: usunięcie `if dialog.exec() != Accepted: return` w `EkranZamkniecia._zamknij_miesiac`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, lambda conn: _wpis_kosztowy(conn, miesiac=f"{ROK}-01")
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        ekran._selektor_miesiaca.setCurrentText(f"{ROK}-01")
        qtbot.waitUntil(
            lambda: ekran._stan_miesiaca is not None and ekran._stan_miesiaca.okres == f"{ROK}-01",
            timeout=5000,
        )
        qtbot.waitUntil(lambda: ekran._przycisk_zamknij_miesiac.isEnabled(), timeout=5000)

        pokazane: list[QDialog] = []
        monkeypatch.setattr(
            ekran_modul._PotwierdzZamkniecieMiesiacaDialog,
            "exec",
            lambda self: pokazane.append(self) or QDialog.DialogCode.Rejected,
        )

        ekran._przycisk_zamknij_miesiac.click()
        _oproznij_kolejke(qtbot, pomost_zadan, watek)

        assert len(pokazane) == 1
        assert (
            _z_dysku(sciezka_bazy, lambda c: kpir_zamkniecie.czy_zamkniety(c, f"{ROK}-01"))
            is False
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowany_remanent_poczatkowy_nic_nie_zapisuje(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """C305#2: „Anuluj” w potwierdzeniu remanentu początkowego nie zapisuje remanentu. Formularz jest
    poprawny (1 szt. × 45 000,00 zł = 45 000,00 zł), więc potwierdzenie jest jedyną bramką przed zapisem.

    MUTACJA: usunięcie `if potwierdzenie.exec() != Accepted: return` w `_wpisz_remanent_poczatkowy`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._przycisk_remanent_poczatkowy.isEnabled(), timeout=5000)

        pokazane: list[QDialog] = []
        monkeypatch.setattr(
            ekran_modul._RemanentPoczatkowyDialog, "exec", _zatwierdz_jedna_pozycje
        )
        monkeypatch.setattr(
            ekran_modul._PotwierdzRemanentDialog,
            "exec",
            lambda self: pokazane.append(self) or QDialog.DialogCode.Rejected,
        )

        ekran._przycisk_remanent_poczatkowy.click()
        _oproznij_kolejke(qtbot, pomost_zadan, watek)

        assert len(pokazane) == 1
        assert (
            _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "poczatkowy"),
            )
            is None
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_anulowany_remanent_koncowy_nic_nie_zapisuje(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """C305#2: „Anuluj” w potwierdzeniu remanentu końcowego nie zapisuje remanentu. Rok ma już początkowy,
    więc jedyny zapis do odwołania to końcowy; po anulowaniu jego wartość w bazie to nadal brak.

    MUTACJA: usunięcie `if potwierdzenie.exec() != Accepted: return` w `_wpisz_remanent_koncowy`."""
    cfg, watek, sciezka_bazy = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, _rok_gotowy_bez_remanentu_koncowego
    )
    try:
        stan = StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test")
        ekran = EkranZamkniecia(cfg, watek, stan)
        qtbot.addWidget(ekran)

        with pomost_zadan.czekaj_na(
            qtbot, ekran_modul._POL_MIESIACE_ROKU, ekran_modul._POL_GOTOWOSC_ROKU, timeout=5000
        ):
            ekran.odswiez()
        qtbot.waitUntil(lambda: ekran._przycisk_remanent_koncowy.isEnabled(), timeout=5000)

        pokazane: list[QDialog] = []
        monkeypatch.setattr(ekran_modul._RemanentKoncowyDialog, "exec", _zatwierdz_jedna_pozycje)
        monkeypatch.setattr(
            ekran_modul._PotwierdzRemanentDialog,
            "exec",
            lambda self: pokazane.append(self) or QDialog.DialogCode.Rejected,
        )

        ekran._przycisk_remanent_koncowy.click()
        _oproznij_kolejke(qtbot, pomost_zadan, watek)

        assert len(pokazane) == 1
        assert (
            _z_dysku(
                sciezka_bazy,
                lambda c: kpir_zamkniecie_roku.wartosc_remanentu(c, ROK, "koncowy"),
            )
            is None
        )
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_wynik_otwarcia_miesiaca_idzie_przez_obsluge_polecenia(qtbot, monkeypatch, watek_gotowy):
    """Uwaga 5 z recenzji 361: test wołał `_pokaz_wynik_otwarcia_miesiaca` wprost, więc usunięcie gałęzi
    `_POL_OTWORZ_MIESIAC` w `_wynik_gotowy` zostawiało go zielonym. Tu wynik idzie przez identyfikator polecenia.
    Ręcznie: wynik ma jeden plik `kpir-2026-03.xml` i jedno ostrzeżenie, więc komunikat zawiera nazwę pliku oraz tekst
    ostrzeżenia, a panel eksportu dostaje dokładnie ten plik. Bez gałęzi `_POL_OTWORZ_MIESIAC` lista komunikatów
    zostaje pusta, a panel nic nie dostaje."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2])
    )
    ustawione: list[object] = []
    monkeypatch.setattr(ekran._panel_eksportu, "ustaw_pliki", lambda sciezki: ustawione.append(sciezki))
    plik = Path("kpir-2026-03.xml")
    wynik = uslugi_kpir.WynikOtwarciaMiesiaca(pliki=[plik], ostrzezenia=("JPK_V7M za 2026-03 jest już złożony.",))

    ekran._wynik_gotowy(ekran_modul._POL_OTWORZ_MIESIAC, wynik)

    assert ustawione == [[plik]]
    assert len(komunikaty) == 1
    assert "Otwarcie zapisane" in komunikaty[0]
    assert "kpir-2026-03.xml" in komunikaty[0]
    assert "JPK_V7M za 2026-03 jest już złożony." in komunikaty[0]


def test_otwarcie_miesiaca_pokazuje_komunikat_i_pliki_eksportu(qtbot, monkeypatch, watek_gotowy):
    """N1 z recenzji 169: po sukcesie otwarcia miesiąca okno nie pokazywało komunikatu ani plików eksportu, a CLI i strona
    pokazywały. Ręcznie: eksport po otwarciu to jeden plik, więc komunikat ma zawierać jego nazwę. Bez poprawki
    gałąź `_POL_OTWORZ_MIESIAC` tylko odświeża ekran i lista komunikatów zostaje pusta."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    komunikaty: list[str] = []
    monkeypatch.setattr(
        ekran_modul.QMessageBox, "information", lambda *a, **k: komunikaty.append(a[2])
    )
    ustawione: list[object] = []
    monkeypatch.setattr(ekran._panel_eksportu, "ustaw_pliki", lambda sciezki: ustawione.append(sciezki))
    plik = Path("kpir-2026-03.xml")

    ekran._pokaz_wynik_otwarcia_miesiaca(uslugi_kpir.WynikOtwarciaMiesiaca(pliki=[plik], ostrzezenia=()))

    assert ustawione == [[plik]]
    assert len(komunikaty) == 1
    assert "Otwarcie zapisane" in komunikaty[0]
    assert "kpir-2026-03.xml" in komunikaty[0]


def test_otwarcie_miesiaca_pustym_powodem_pokazuje_komunikat(qtbot, monkeypatch, watek_gotowy):
    """Uwaga 4 z recenzji 361: po OK z pustym albo białym powodem okno zamykało się bez słowa. Teraz pokazuje
    komunikat i nie wysyła polecenia. Anulowanie (Cancel) zostaje ciche. Ręcznie: powód z samych spacji po `strip()`
    jest pusty, więc to ten sam przypadek co pusty ciąg."""
    cfg, watek, _ = watek_gotowy
    ekran = EkranZamkniecia(cfg, watek, StanAplikacji(rok_domyslny=ROK, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)
    ekran._stan_miesiaca = SimpleNamespace(zamkniety=True, okres="2026-03")
    monkeypatch.setattr(ekran, "_stan_zgodny_z_selektorem", lambda stan: True)
    ostrzezenia: list[tuple] = []
    monkeypatch.setattr(ekran_modul.QMessageBox, "warning", lambda *a, **k: ostrzezenia.append(a))
    wyslane: list[object] = []
    monkeypatch.setattr(ekran._kontekst, "wyslij", lambda *a, **k: wyslane.append(a))

    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("   ", True))
    ekran._otworz_miesiac()
    assert len(ostrzezenia) == 1
    assert "Podaj powód otwarcia miesiąca" in ostrzezenia[0][2]
    assert wyslane == []

    monkeypatch.setattr(ekran_modul.QInputDialog, "getText", lambda *a, **k: ("", False))
    ekran._otworz_miesiac()
    assert len(ostrzezenia) == 1
    assert wyslane == []
