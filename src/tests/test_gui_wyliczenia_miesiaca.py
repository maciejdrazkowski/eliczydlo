"""Ekran „Rozliczenie miesiąca — Wyliczenia" (b, krok 4 z 7) —
czwarty z pięciu ekranów procesu, zbudowany po Kontroli, Dokumentach i
Banku. `uslugi.rozliczenie.wyliczenia_miesiaca` sama ma już pełne
pokrycie domenowe w `test_uslugi_rozliczenie_procesy.py` (trzy pozycje,
VAT z realnym źródłem, `razem_tekst`, zastrzeżenia, `policzono_ts`
zawsze pusty) — ten plik NIE powtarza tamtych testów, sprawdza tylko, że
ekran poprawnie gestuje TRZY stany bramkujące PRZED wywołaniem (poza
zakresem księgi / brak stawek / pusta księga) i poprawnie renderuje
wynik, kiedy woła."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kontekst import Kontekst
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.screens.wyliczenia_miesiaca import EkranWyliczeniaMiesiaca
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import jpk as uslugi_jpk
from tests.conftest import NIP_TESTOWY, kontekst_testowy, oznacz_podmiot, oznacz_profil_vat, zasiej_zbieg_tytulow

ROK = 2026
OKRES = f"{ROK}-08"


def _cfg(tmp_path, *, rok_rozpoczecia: int = ROK, miesiac_rozpoczecia: int = 7, dzien: int = 14) -> Konfiguracja:
    """`data_rozpoczecia = 2026-07-14` powtarza `test_uslugi_rozliczenie_
    procesy.py::cfg_conn` — ten sam dzień, dla którego 2026 ma
    zakodowany moduł stawek, więc `wyliczenia_miesiaca("2026-08")`
    naprawdę liczy, nie odmawia."""
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY, "forma_prawna": "jdg"},
            "podatnik": {
                "imie": "Jan",
                "nazwisko": "Testowy",
                "data_urodzenia": "1990-01-01",
                "email": "test@example.com",
            },
            "dzialalnosc": {
                "data_rozpoczecia": date(rok_rozpoczecia, miesiac_rozpoczecia, dzien)
            },
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {"kod_urzedu_skarbowego": "0202"},
        },
    )


def _wpis_kosztowy(conn: sqlite3.Connection, *, rok: int, miesiac: str, opis: str) -> None:
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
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
        ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Dostawca', 'ul. Testowa 1', ?,
                  0, 0, 0, 100, 0, 0, 0, 0, 0, 0, '', 'dowod_wewnetrzny', 0)
        """,
        (rok, nastepny_lp, miesiac, f"{miesiac}-15", opis),
    )
    conn.commit()


def _wpis_przychodowy(conn: sqlite3.Connection, *, rok: int, miesiac: str, przychod: str) -> None:
    nastepny_lp = conn.execute(
        "SELECT COALESCE(MAX(lp), 0) + 1 FROM kpir_wpis WHERE rok = ?", (rok,)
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
        ) VALUES (?, ?, ?, ?, 'RECZNY/2', 'Odbiorca', 'ul. Testowa 1', 'sprzedaz testowa',
                  0, ?, ?, 0, 0, 0, 0, 0, 0, 0, '', 'dowod_wewnetrzny', 0)
        """,
        (rok, nastepny_lp, miesiac, f"{miesiac}-15", przychod, przychod),
    )
    conn.commit()


# --- Adapter (bez Qt) ---------------------------------------------------


@pytest.fixture
def conn(tmp_path):
    polaczenie = db.polacz(tmp_path / "test.db")
    db.migruj(polaczenie)
    zasiej_zbieg_tytulow(polaczenie)
    oznacz_podmiot(polaczenie)
    # Nazwa pozycji PIT idzie z formy profilu (`nazwa_i_symbol_zaliczki_pit`): bez profilu byłaby to „Zaliczka PIT”.
    # Scena jest liniowa, jak w teście oczekuje „PIT-36L”.
    oznacz_profil_vat(polaczenie)
    yield polaczenie
    polaczenie.close()


@pytest.fixture
def kontekst() -> Kontekst:
    return kontekst_testowy()


def test_pobierz_wyliczenia_miesiaca_ma_trzy_pozycje_w_kolejnosci(tmp_path, conn, kontekst):
    cfg = _cfg(tmp_path)

    wyliczenia = polecenia.pobierz_wyliczenia_miesiaca(cfg, conn, OKRES, kontekst=kontekst)

    assert [p.nazwa for p in wyliczenia.pozycje] == ["PIT-36L", "Składka zdrowotna", "VAT"]
    assert wyliczenia.policzono_ts == ""
    # JDG prowadzi KPiR, więc źródła są wpisami KPiR i przycisk „Pokaż źródła” ma działać.
    assert wyliczenia.zrodla_kpir is True


# --- Ekran (przez wątek roboczy) ----------------------------------------


def _uruchom_watek(qtbot, pomost_zadan, tmp_path, cfg_kwargs=None, przygotuj=None):
    cfg = _cfg(tmp_path, **(cfg_kwargs or {}))
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    oznacz_profil_vat(conn_setup)
    zasiej_zbieg_tytulow(conn_setup)
    oznacz_podmiot(conn_setup)
    if przygotuj is not None:
        przygotuj(conn_setup, cfg)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek, sciezka_bazy


def _pokaz_i_czekaj(qtbot, ekran, okres=OKRES) -> None:
    ekran._pole_okres.setText(okres)
    ekran._pokaz()
    qtbot.waitUntil(lambda: ekran._stan is not None, timeout=5000)


def test_pusta_ksiega_pokazuje_realne_zera_nie_kreske(qtbot, tmp_path, pomost_zadan):
    """Zasada #2 zadania: miesiąc bez wpisów dostaje prawdziwe
    `Decimal("0")`, nie kreskę — karty mają pokazać „0,00 zł"."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._wyliczenia is not None, timeout=5000)

        assert ekran._karta_pit._kwota.text() == "0,00 zł"
        assert "Brak wpisów KPiR" in ekran._baner.text()
        assert ekran._przycisk_przelicz.isEnabled()
        assert ekran._przycisk_zrodla.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_miesiac_poza_zakresem_nie_wola_wyliczenia(qtbot, tmp_path, pomost_zadan, monkeypatch):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        wolania = []

        def _licz(cfg, conn, okres, *, kontekst):
            wolania.append(okres)
            raise RuntimeError("wyliczenie nie powinno być zlecone poza zakresem")

        monkeypatch.setattr(polecenia, "pobierz_wyliczenia_miesiaca", _licz)
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        # data_rozpoczecia = 2026-07-14, więc styczeń tego samego roku
        # jest poza zakresem księgi.
        _pokaz_i_czekaj(qtbot, ekran, okres=f"{ROK}-01")
        # Zlecenie wyliczenia (jeśli by poszło) jest już w kolejce wątku w chwili
        # ustawienia `_stan`; czekamy, aż kolejka się opróżni, zanim spojrzymy na licznik.
        qtbot.waitUntil(lambda: watek.zadan_w_toku() == 0, timeout=5000)

        assert wolania == []
        assert ekran._wyliczenia is None
        assert "poza zakresem" in ekran._baner.text().lower()
        assert ekran._karta_pit._kwota.text() == "—"
        assert not ekran._przycisk_przelicz.isEnabled()
        assert not ekran._przycisk_zrodla.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_brak_stawek_dla_roku_pokazuje_kreske_nie_zero(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Stan 9 ekranu: rok bez zakodowanego modułu stawek — karty „—",
    NIGDY `0,00 zł`, przyciski wyłączone."""
    cfg, watek, _ = _uruchom_watek(
        qtbot, pomost_zadan, tmp_path, cfg_kwargs={"rok_rozpoczecia": 2099, "miesiac_rozpoczecia": 1, "dzien": 1}
    )
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        wolania = []

        def _licz(cfg, conn, okres, *, kontekst):
            wolania.append(okres)
            raise RuntimeError("wyliczenie nie powinno być zlecone bez stawek")

        monkeypatch.setattr(polecenia, "pobierz_wyliczenia_miesiaca", _licz)
        _pokaz_i_czekaj(qtbot, ekran, okres="2099-01")
        qtbot.waitUntil(lambda: watek.zadan_w_toku() == 0, timeout=5000)

        assert wolania == []
        assert ekran._wyliczenia is None
        assert "brak zakodowanych stawek" in ekran._baner.text().lower()
        assert ekran._karta_pit._kwota.text() == "—"
        assert ekran._karta_vat._kwota.text() == "—"
        assert not ekran._przycisk_przelicz.isEnabled()
        assert not ekran._przycisk_zrodla.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def _nadwyzka_zero_na_okres(cfg, conn: sqlite3.Connection) -> None:
    """Działalność startuje 14.07, a w programie nie ma deklaracji za lipiec, więc P_39 za sierpień
    program bierze tylko z wpisu człowieka (`jpk.brak_nadwyzki_otwarcia`, bez zgadywania). Scena nie ma
    faktur VAT, więc wpisuje jawne zero; ta sama funkcja co `jpk nadwyzka-otwarcia`."""
    uslugi_jpk.ustaw_nadwyzke_otwarcia(cfg, conn, OKRES, "0", kontekst=kontekst_testowy())


def test_przelicz_ponownie_odswieza_po_nowym_wpisie(qtbot, tmp_path, pomost_zadan):
    """Dowód mutacyjny na poziomie ekranu, ale przez zmianę stanu bazy
    MIĘDZY dwoma kliknięciami (nie przez samą akcję ekranu, bo `Przelicz
    ponownie` jest czystym odczytem — kontrakt: „etykieta sugeruje
    mutację, a operacja nią nie jest"). Fixture RÓŻNICUJE: pierwsze
    „Pokaż" widzi pustą księgę (razem 0,00 zł), po dopisaniu wpisu
    przychodowego drugie „Przelicz ponownie" ma zobaczyć inną liczbę."""
    cfg, watek, sciezka_bazy = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._wyliczenia is not None, timeout=5000)
        razem_przed = ekran._etykieta_razem.text()
        assert ekran._karta_pit._kwota.text() == "0,00 zł"

        conn = db.polacz(sciezka_bazy)
        _nadwyzka_zero_na_okres(cfg, conn)
        _wpis_przychodowy(conn, rok=ROK, miesiac=OKRES, przychod="6000.00")
        conn.close()

        ekran._przycisk_przelicz.click()
        # Rachunek ręczny: przychód 6000,00 zł, bez kosztów, bez wpłat zaliczek i składki,
        # więc dochód narastająco to 6000,00 zł, a PIT liniowy to 19% z 6000 = 1140,00 zł.
        # Zaliczka miesięczna jest płatna w całości, silnik miesięczny nie stosuje progu z art. 44 ust. 15.
        oczekiwana_kwota = f"{formatuj_kwote(Decimal('1140.00'))} zł"
        qtbot.waitUntil(lambda: ekran._karta_pit._kwota.text() == oczekiwana_kwota, timeout=5000)
        assert ekran._etykieta_razem.text() != razem_przed
        assert "Wyliczenia zakończone" in ekran._baner.text()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_pokaz_zrodla_wypisuje_wpis_kpir(qtbot, tmp_path, pomost_zadan, monkeypatch):
    def _przygotuj(conn, cfg):
        _nadwyzka_zero_na_okres(cfg, conn)
        _wpis_kosztowy(conn, rok=ROK, miesiac=OKRES, opis="zakup materiałów biurowych")
        # Wpis z innego miesiąca: źródła sierpnia nie mogą go pokazać.
        _wpis_kosztowy(conn, rok=ROK, miesiac=f"{ROK}-07", opis="wpis lipcowy")

    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, przygotuj=_przygotuj)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._wyliczenia is not None, timeout=5000)

        wolania = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda *a, **k: wolania.append(a) or QMessageBox.StandardButton.Ok,
        )
        ekran._pokaz_zrodla()
        qtbot.waitUntil(lambda: len(wolania) == 1, timeout=5000)
        tekst = wolania[0][2]
        assert "zakup materiałów biurowych" in tekst
        # Kol. 12 = 100 zł (towary), kol. 13, 14, 15 i 16 = 0: linia ma pokazać 100,00 zł raz i bez wydatków.
        assert "przychód 0,00 zł, towary 100,00 zł" in tekst
        assert "koszty uboczne" not in tekst
        assert "wydatki" not in tekst
        assert tekst.count("100,00 zł") == 1
        assert "wpis lipcowy" not in tekst
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_odczytu_po_udanym_pokazie_nie_zostawia_kart_z_poprzedniego_wyniku(
    qtbot, tmp_path, pomost_zadan, monkeypatch, zapadka_okien_bledu
):
    """Stan 5: drugie „Pokaż" (po udanym pierwszym), które pada, nie może
    zostawić na ekranie kart i banera z pierwszego, udanego wyliczenia —
    inaczej „Wyliczenia zakończone dla {stary okres}" zostaje widoczne
    jako aktualny wynik dla okresu, który właśnie NIE policzył się."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._wyliczenia is not None, timeout=5000)
        assert ekran._karta_pit._kwota.text() == "0,00 zł"
        assert ekran._przycisk_przelicz.isEnabled()

        def _wybuchnij(cfg, conn, okres, *, kontekst):
            raise RuntimeError("baza zwróciła błąd")

        monkeypatch.setattr(polecenia, "pobierz_stan_rozliczenia_miesiaca", _wybuchnij)

        ekran._pokaz()
        qtbot.waitUntil(lambda: len(zapadka_okien_bledu) == 1, timeout=5000)

        assert ekran._wyliczenia is None
        assert ekran._karta_pit._kwota.text() == "—"
        tekst = ekran._baner.text().lower()
        assert "wyliczenia zakończone" not in tekst
        assert "błąd odczytu" in tekst
        assert not ekran._przycisk_przelicz.isEnabled()
        assert not ekran._przycisk_zrodla.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_ustaw_okres_wpisuje_miesiac_bez_odczytu_a_odswiez_czyta(qtbot, tmp_path, pomost_zadan, monkeypatch):
    """Miesiąc z nagłówka wchodzi do pola i nic nie czyta; odczyt zleca dopiero `odswiez`."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)
        odczyty: list[tuple[object, ...]] = []
        wyslij_oryginalny = ekran._kontekst.wyslij

        def licznik(*a, **k):
            odczyty.append(a)
            return wyslij_oryginalny(*a, **k)

        monkeypatch.setattr(ekran._kontekst, "wyslij", licznik)

        ekran.ustaw_okres(OKRES)

        assert ekran._pole_okres.text() == OKRES
        assert odczyty == []

        ekran.odswiez()
        assert len(odczyty) == 1
        qtbot.waitUntil(lambda: ekran._wyliczenia is not None, timeout=5000)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podmiot_zmieniony_czysci_widok(qtbot, tmp_path, pomost_zadan):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
        qtbot.addWidget(ekran)

        _pokaz_i_czekaj(qtbot, ekran)
        qtbot.waitUntil(lambda: ekran._wyliczenia is not None, timeout=5000)

        ekran._podmiot_zmieniony(NIP_TESTOWY)

        assert ekran._stan is None
        assert ekran._wyliczenia is None
        assert ekran._baner.text() == ""
        assert ekran._karta_pit._kwota.text() == "—"
        assert ekran._etykieta_razem.text() == "Razem do zapłaty: —"
        assert not ekran._przycisk_przelicz.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_podmiot_zmieniony_w_trakcie_ladowania_zdejmuje_zaslone(qtbot, tmp_path, pomost_zadan):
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
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek)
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
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_spozniony_stan_za_stary_miesiac_nie_wchodzi_na_ekran(qtbot, tmp_path, pomost_zadan):
    """Strzałka w nagłówku przed odpowiedzią: wynik za poprzedni miesiąc jest odrzucany, karty zostają puste."""
    cfg, watek, _sciezka = _uruchom_watek(qtbot, pomost_zadan, tmp_path)
    try:
        ekran = EkranWyliczeniaMiesiaca(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
        qtbot.addWidget(ekran)
        ekran._pole_okres.setText("2026-08")
        ekran._pokaz()  # zlecenie za sierpień jest w locie
        ekran._pole_okres.setText("2026-09")  # nagłówek przeszedł na wrzesień

        ekran._po_stanie(
            SimpleNamespace(okres="2026-08", kroki=(None, None, None, None), poza_zakresem_ksiegi=False)
        )

        assert ekran._stan is None
    finally:
        watek.zatrzymaj()
        watek.wait()
