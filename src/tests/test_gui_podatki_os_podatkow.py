"""Sekcja „Oś progów i terminy do końca roku" ekranu Podatki.

Pełny ekran przez wątek roboczy, wzorem `test_gui_rozliczenie_roczne.py`.
Warstwa usług ma własny plik bez Qt (`test_uslugi_os_podatkow.py`) z rachunkiem
ręcznym liczb — tutaj sprawdzane jest wyłącznie to, co robi OKNO: sekcja
pobiera daneadapterem (`pobierz_os_podatkow`), wypełnia tabelę czterema
pozycjami z gotowymi napisami, pokazuje założenie prognozy i terminy,
a rok bez wartości na rok 2028 wyświetla się jako „nieznany" z powodem,
nie jako błąd.

Adapter `klienci.polecenia.pobierz_os_podatkow` bierze dzień odczytu z `date.today()`,
więc test podmienia `date` w tym module na dzień 2026-05-10 (`_dzien_odczytu_osi`).
Dopiero wtedy wynik nie zależy od zegara maszyny. Bez tego test z 1 stycznia 2027 r.
dostaje `rok_zakonczony=True`, prognoza nie podaje miesiąca przekroczenia i asercja
`"2026-07"` pada (R068).
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import styl
from eliczydlo.gui.screens import podatki as ekran_modul
from eliczydlo.gui.screens.podatki import EkranPodatki
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.kpir import model as kpir_model
from eliczydlo.kpir import zamkniecie
from eliczydlo.klienci import polecenia as klienci_polecenia
from eliczydlo.podatki import profil as podatki_profil
from tests.conftest import NIP_TESTOWY, oznacz_podmiot, zasiej_zbieg_tytulow

ROK = 2026
DZIEN_ODCZYTU = date(2026, 5, 10)


class _DzienOdczytu(date):
    """`date` z ustalonym `today()`: adapter czyta dzień z zegara, a test ma mieć wynik niezależny od zegara."""

    @classmethod
    def today(cls) -> date:
        return DZIEN_ODCZYTU


@pytest.fixture(autouse=True)
def _dzien_odczytu_osi(monkeypatch):
    monkeypatch.setattr(klienci_polecenia, "date", _DzienOdczytu)


def _cfg(tmp_path: Path) -> Konfiguracja:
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


def _przygotuj_rok_2026(conn: sqlite3.Connection) -> None:
    """Trzy zamknięte miesiące po 20 000 zł dochodu (skala, zwolniony VAT):
    dochód 60 000 z progu 120 000 — „przed progiem", przekroczenie przy
    równym tempie (20 000/mies.) w miesiącu siódmym, 2026-07."""
    zasiej_zbieg_tytulow(conn)
    podatki_profil.zapisz(
        conn,
        obowiazuje_od=date(ROK, 1, 1),
        forma_opodatkowania="skala",
        status_vat="zwolniony",
        czestotliwosc_jpk="miesieczna",
        kod_urzedu_skarbowego="2213",
        nazwa_urzedu="Urząd Skarbowy Testowy",
        adres_urzedu="ul. Testowa 1, 00-001 Testowo",
    )
    kpir_model.zapisz_remanent_poczatkowy(
        conn, rok=ROK, data_spisu=date(ROK, 1, 1), wartosc=Decimal("0")
    )
    for numer in range(1, 4):
        miesiac = f"{ROK}-{numer:02d}"
        lp = conn.execute(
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
            ) VALUES (?, ?, ?, ?, 'RECZNY/1', 'Kontrahent', 'ul. Testowa 2',
                      'wpis testowy', 0, 20000, 20000, 0, 0, 0, 0, 0, 0, 0, '',
                      'dowod_wewnetrzny', 0)
            """,
            (ROK, lp, miesiac, f"{miesiac}-15"),
        )
        zamkniecie.zamknij_miesiac(conn, miesiac)
    conn.commit()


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


def _ekran(qtbot, cfg, watek) -> EkranPodatki:
    e = EkranPodatki(cfg, watek, StanAplikacji(srodowisko_domyslne="test"))
    qtbot.addWidget(e)
    return e


def _teksty_wiersza(ekran: EkranPodatki, wiersz: int) -> list[str]:
    return [
        ekran._tabela_os.item(wiersz, kolumna).text()
        for kolumna in range(ekran._tabela_os.columnCount())
    ]


def test_oś_pokazuje_cztery_pozycje_z_prognoza_i_terminami(
    qtbot, tmp_path, pomost_zadan
):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText(str(ROK))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OS_PODATKOW):
            ekran._przycisk_os.click()

        assert ekran._przycisk_os.isEnabled(), "przycisk ma wrócić po odpowiedzi"
        assert ekran._tabela_os.rowCount() == 4
        assert "forma skala" in ekran._etykieta_os_naglowek.text()
        assert "zamknięte miesiące księgi: 3" in ekran._etykieta_os_naglowek.text()

        skala = _teksty_wiersza(ekran, 0)
        assert skala[0] == "Próg skali podatkowej"
        assert skala[1] == "przed progiem wg księgi"
        assert "60000,00 z 120000,00 zł" == skala[2]
        assert "60000,00 zł" == skala[3]
        assert "2026-07" in skala[4]
        assert skala[5].startswith("Dolne oszacowanie")

        # Założenie równego tempa i terminarz mają treść po odpowiedzi.
        assert "RÓWNEGO tempa" in ekran._etykieta_os_zalozenie.text()
        assert ekran._etykieta_os_terminy.text().startswith("Terminy z terminarza programu do 31.12.2026")
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rok_bez_wartosci_to_pozycje_nieznane_nie_blad(qtbot, tmp_path, pomost_zadan):
    """Rok 2028 bez stawek i reguł: okno pokazuje „nieznany" z powodem
    w kolumnie Powód — nie okno błędu i nie zera."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText("2028")
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OS_PODATKOW):
            ekran._przycisk_os.click()

        assert ekran._przycisk_os.isEnabled()
        assert ekran._tabela_os.rowCount() == 4
        for wiersz in range(4):
            teksty = _teksty_wiersza(ekran, wiersz)
            # Zdrowotna liczy się tylko na liniowym: przy profilu skala to „nie dotyczy”
            # z powodem, nie brak danych (tak samo jak wydruk CLI na 2028).
            zdrowotna = teksty[0].startswith("Limit odliczenia składki zdrowotnej")
            assert teksty[1] == ("nie dotyczy" if zdrowotna else "nieznany"), teksty
            assert teksty[2] == "—"
            assert teksty[5], f"pozycja {teksty[0]} ma mieć powód"
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_zly_rok_ostrzezenie_bez_zlecenia(qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu):
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText("dwa tysiące")
        liczba_przed = len(pomost_zadan.wyniki)
        ekran._przycisk_os.click()
        qtbot.wait(50)

        assert len(pomost_zadan.wyniki) == liczba_przed
        assert [w.metoda for w in zapadka_okien_bledu.statyczne] == ["warning"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_rok_piecioznakowy_to_ostrzezenie_bez_zlecenia(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu
):
    """Literówka `20266` przechodzi `isdigit`, więc bez sprawdzenia długości leciała do usługi
    i stamtąd jako błąd (`date(20266, 12, 1)`). Rok ma cztery cyfry, inaczej okno ostrzeżenia."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText("20266")
        liczba_przed = len(pomost_zadan.wyniki)
        ekran._przycisk_os.click()
        qtbot.wait(50)

        assert len(pomost_zadan.wyniki) == liczba_przed
        assert [w.metoda for w in zapadka_okien_bledu.statyczne] == ["warning"]
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_blad_osi_pokazuje_okno_i_odblokowuje_przycisk(
    qtbot, tmp_path, pomost_zadan, zapadka_okien_bledu, monkeypatch
):
    """Odmowa usługi osi nie wpadała w `else: return` w `_blad`: przycisk „Pokaż oś” zostawał
    wyłączony, a okno milczało. Teraz błąd dostaje okno i przycisk wraca, a stara oś znika."""

    def _odmowa(*_argumenty, **_opcje):
        raise ValueError("rok poza zakresem tablic")

    monkeypatch.setattr(ekran_modul.polecenia, "pobierz_os_podatkow", _odmowa)
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText(str(ROK))
        with pomost_zadan.czekaj_na_blad(qtbot, ekran_modul._POL_OS_PODATKOW, timeout=5000):
            ekran._przycisk_os.click()
        qtbot.waitUntil(lambda: ekran._przycisk_os.isEnabled(), timeout=5000)

        assert len(zapadka_okien_bledu) == 1
        assert "rok poza zakresem tablic" in zapadka_okien_bledu[0].tekst
        assert ekran._tabela_os.rowCount() == 0
    finally:
        watek.zatrzymaj()
        watek.wait()


def _wysokosc_tabeli_z_wierszy(wiersze: int) -> int:
    """Nagłówek i `wiersze` wierszy danych wprost z tokenów, którymi `zastosuj_wyglad_tabeli` ustawia tabelę."""
    return styl.WYSOKOSC_NAGLOWKA_TABELI + wiersze * styl.WYSOKOSC_WIERSZA_TABELI


def test_tabela_platnosci_i_wyliczenia_skladki_mieszcza_pelne_wiersze(qtbot, tmp_path, pomost_zadan):
    """Płatności: trzy pozycje (PIT-36L, zdrowotna, VAT) i pasek przewijania. Wyliczenie składki: najwyżej sześć rubryk.
    Dawne 128 i 172 px ucinały wiersze."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        assert ekran._tabela_platnosci.maximumHeight() >= (
            _wysokosc_tabeli_z_wierszy(3) + styl.SZEROKOSC_PASKA_PRZEWIJANIA
        )
        assert ekran._tabela_wyliczenie_skladki.maximumHeight() >= _wysokosc_tabeli_z_wierszy(6)
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_oś_zlecona_za_inny_rok_nie_wchodzi_na_ekran(qtbot, tmp_path, pomost_zadan):
    """Oś zlecona za 2026, a pole roku zmienione na 2027 przed odpowiedzią: odpowiedź za 2026 nie wpisuje
    nagłówka, tabeli ani wyników. Odpowiedź przychodzi prawdziwym sygnałem wątku (`czekaj_na`), bez ręcznego
    wołania `_wynik_gotowy`."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText(str(ROK))
        pustka = ekran._etykieta_os_naglowek.text()
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OS_PODATKOW):
            ekran._przycisk_os.click()
            ekran._pole_rok_os.setText("2027")

        assert ekran._rok_zlecenia_os == ROK
        assert ekran._tabela_os.rowCount() == 0
        assert ekran._etykieta_os_naglowek.text() == pustka
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_oś_zlecona_za_ten_sam_rok_wchodzi_na_ekran(qtbot, tmp_path, pomost_zadan):
    """Kontrola: odpowiedź za zlecony rok wchodzi, więc test wyżej nie przechodzi przez przypadek."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText(str(ROK))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OS_PODATKOW):
            ekran._przycisk_os.click()

        assert ekran._tabela_os.rowCount() == 4
    finally:
        watek.zatrzymaj()
        watek.wait()


def test_odrzucona_oś_odblokowuje_przycisk(qtbot, tmp_path, pomost_zadan):
    """Odpowiedź osi za inny rok nie wchodzi na ekran, ale przycisk „Pokaż oś” wraca do stanu aktywnego:
    bez tego po zmianie roku nie dałoby się policzyć osi ponownie."""
    cfg, watek, _ = _uruchom_watek(qtbot, pomost_zadan, tmp_path, _przygotuj_rok_2026)
    try:
        ekran = _ekran(qtbot, cfg, watek)
        ekran._pole_rok_os.setText(str(ROK))
        with pomost_zadan.czekaj_na(qtbot, ekran_modul._POL_OS_PODATKOW):
            ekran._przycisk_os.click()
            ekran._pole_rok_os.setText("2027")

        assert ekran._tabela_os.rowCount() == 0
        assert ekran._przycisk_os.isEnabled()
    finally:
        watek.zatrzymaj()
        watek.wait()
