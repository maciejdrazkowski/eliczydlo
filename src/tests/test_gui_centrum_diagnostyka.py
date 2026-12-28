"""Ekran „Centrum systemu > Diagnostyka".
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import centrum_diagnostyka as diagnostyka_modul
from eliczydlo.gui.screens.centrum_diagnostyka import (
    _ZDANIE_WYNIKI_NIEURUCHOMIONE,
    EkranCentrumDiagnostyka,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi import diagnostyka as uslugi_diagnostyka
from eliczydlo.uslugi import harmonogram
from tests.conftest import NIP_TESTOWY


def _cfg(tmp_path) -> Konfiguracja:
    return Konfiguracja(
        katalog_glowny=tmp_path,
        dane_surowe={
            "baza": {"migracja_przy_starcie": True},
            "harmonogram": {"system": "schtasks"},
            "firma": {"nazwa": "Testowa Firma", "nip": NIP_TESTOWY},
            "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
            "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
            "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
            "sekrety": {"zrodlo": "dpapi", "katalog": str(tmp_path / "sekrety-nieistniejace")},
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
            "backup": {"zrzuty_katalog_lokalny": "dane/backup", "cele": []},
        },
    )


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    sciezka_bazy = tmp_path / "test.db"

    conn_setup = db.polacz(sciezka_bazy)
    db.migruj(conn_setup)
    conn_setup.close()

    watek = WatekBazy(cfg, sciezka_bazy)
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def test_przycisk_eksportu_pakietu_jest_trwale_wylaczony_z_powodem(qtbot, watek_gotowy):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    # Kontrakt, dziewięć stanów, stan 7: `uslugi.diagnostyka.eksportuj_pakiet`
    # celowo NIE istnieje, dopóki redaktor danych wrażliwych nie powstanie
    # — przycisk wyłączony z podanym powodem, nigdy ukryty.
    assert not ekran._przycisk_eksport.isEnabled()
    assert "redakcja" in ekran._przycisk_eksport.toolTip().lower()


def test_pelny_test_wypelnia_piec_pozycji_i_stan_pusty_dziennika(
    qtbot, watek_gotowy, pomost_zadan
):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    # Szóstka obszarów z kontraktu: Migracje, Automat KSeF, Certyfikat,
    # Reguły, Dysk, Zaległe pliki.
    assert ekran._tabela_wyniki.rowCount() == 6
    obszary = {
        ekran._tabela_wyniki.item(w, 0).text() for w in range(ekran._tabela_wyniki.rowCount())
    }
    assert obszary == {"Migracje", "Automat KSeF", "Certyfikat", "Reguły", "Dysk", "Zaległe pliki"}

    # Świeża baza testowa: żadnych zdarzeń nieudanych — stan pusty jako
    # dosłowne zdanie, nie pusta lista.
    assert ekran._lista_incydentow.count() == 1
    assert ekran._lista_incydentow.item(0).text() == "Brak zdarzeń w dzienniku."

    # Certyfikat KSeF nie istnieje w tym katalogu sekretów testowych —
    # kafel ma powiedzieć "nie znaleziono", nigdy fałszywe "OK".
    assert "nie znaleziono" in ekran._kafel_certyfikat.text().lower()


@pytest.mark.parametrize("format_hasla", ["dpapi", "systemd-credentials"])
def test_kafel_hasla_mowi_czym_zaszyfrowano_jak_strona(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch, format_hasla
):
    """Kafel hasła podaje format zapisu z `haslo_p12_format`, tak jak strona. Na serwerze szyfrogram to
    poświadczenie systemd, więc napis „DPAPI” byłby tam nieprawdziwy."""
    cfg, watek = watek_gotowy
    stan = uslugi_diagnostyka.StanSekretow(
        certyfikat_obecny=False,
        certyfikat_srodowisko="test",
        certyfikat_wygasa_tekst="",
        certyfikat_dni_do_wygasniecia=None,
        haslo_p12_zaszyfrowane=True,
        haslo_p12_format=format_hasla,
    )
    monkeypatch.setattr(uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    assert ekran._kafel_haslo.text() == f"Format zapisu hasła .p12: zaszyfrowane ({format_hasla})."


def test_kafel_certyfikatu_w_poswiadczeniach_systemd_mowi_tylko_to_co_wiadomo(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Certyfikat w poświadczeniach systemd nie jest widoczny w tym procesie. Kafel pisze, że nie sprawdzono,
    i nie twierdzi, że certyfikat leży w poświadczeniach workera (tego program nie sprawdził)."""
    cfg, watek = watek_gotowy
    stan = uslugi_diagnostyka.StanSekretow(
        certyfikat_obecny=False,
        certyfikat_srodowisko="test",
        certyfikat_wygasa_tekst="",
        certyfikat_dni_do_wygasniecia=None,
        haslo_p12_zaszyfrowane=True,
        haslo_p12_format="systemd-credentials",
        niesprawdzono_w_procesie=True,
    )
    monkeypatch.setattr(uslugi_diagnostyka, "stan_sekretow", lambda cfg, srodowisko: stan)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    assert ekran._kafel_certyfikat.text() == (
        "Certyfikat KSeF (test): nie sprawdzono w tym procesie, "
        "bo źródłem sekretów są poświadczenia systemd, a certyfikatu nie widać w tym procesie."
    )
    assert "workera" not in ekran._kafel_certyfikat.text()


def test_awaria_sprawdzenia_sekretow_nie_udaje_ze_nic_nie_znaleziono(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 5: `stan_sekretow` rzuca (np. uszkodzony `.p12` —
    `core.sekrety.SekretyError`), a `uslugi.diagnostyka.stan_systemu`
    łapie to i podstawia `_sekrety_puste` (same puste/False pola).
    Kafle certyfikatu i hasła MUSZĄ powiedzieć „nie udało się
    sprawdzić", nigdy „nie znaleziono" — drugie zdanie kłamie, że program
    sprawdził i certyfikatu naprawdę nie ma, podczas gdy sprawdzenie się
    nie powiodło."""
    cfg, watek = watek_gotowy

    def _sekrety_padnij(cfg, srodowisko):
        raise RuntimeError("plik .p12 uszkodzony (symulacja testu)")

    monkeypatch.setattr(uslugi_diagnostyka, "stan_sekretow", _sekrety_padnij)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    for kafel in (ekran._kafel_certyfikat, ekran._kafel_haslo):
        tekst = kafel.text().lower()
        assert "nie udało się sprawdzić" in tekst
        assert "nie znaleziono" not in tekst
        assert "uszkodzony" in tekst


def test_awaria_sprawdzenia_automatu_nie_udaje_zmyslonej_diagnozy(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 5: `harmonogram.stan_automatu` rzuca (np. `dziennik_zdarzen`
    nieczytelny), a `uslugi.diagnostyka.stan_systemu` łapie to i
    podstawia pusty `StanAutomatu` (same `None`/`False`). Ten pusty obiekt
    ma WŁASNY, gotowo brzmiący `.komunikat` („Udane pobranie: NIGDY —
    zarejestruj zadanie…") — kafel NIE MOŻE go pokazać wprost, bo to
    zmyślona diagnoza (nikt nie sprawdził, czy zadanie jest
    zarejestrowane — sprawdzenie się nie powiodło z zupełnie innego
    powodu)."""
    cfg, watek = watek_gotowy

    def _automat_padnij(conn, *, teraz, nazwa_zadania_podmiotu, zapytaj_system=None, **_kwargs):
        raise RuntimeError("dziennik_zdarzen nieczytelny (symulacja testu)")

    monkeypatch.setattr(harmonogram, "stan_automatu", _automat_padnij)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    tekst = ekran._kafel_automat.text().lower()
    assert "nie udało się sprawdzić" in tekst
    assert "dziennik_zdarzen nieczytelny" in tekst
    # Zmyślona diagnoza pustego `StanAutomatu` NIE MOŻE się przecisnąć.
    assert "nigdy" not in tekst
    assert "zarejestruj zadanie" not in tekst


def test_automat_gdy_system_nie_odpowiada_pokazuje_inny_komunikat_niz_brak_zadania(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 6: `schtasks` niedostępny (system
    bez Harmonogramu Windows, obraz okrojony) daje `zadanie_w_systemie =
    None` — inny komunikat niż „NIE MA GO", bo pierwsze wymaga sprawdzenia
    ręcznego, a drugie rejestracji zadania (`uslugi.harmonogram.
    StanAutomatu.komunikat`). Podmieniony `zapytaj_schtasks` (nie
    prawdziwy proces systemowy — reguła 4 zadania) symuluje dokładnie ten
    przypadek bez dotykania prawdziwego Harmonogramu Windows."""
    cfg, watek = watek_gotowy
    monkeypatch.setattr(
        harmonogram, "zapytaj_schtasks", lambda nazwa: None
    )
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    wiersz_automat = next(
        w
        for w in range(ekran._tabela_wyniki.rowCount())
        if ekran._tabela_wyniki.item(w, 0).text() == "Automat KSeF"
    )
    szczegoly = ekran._tabela_wyniki.item(wiersz_automat, 2).text().lower()
    assert "nie udało się zapytać systemu" in szczegoly
    assert "nie ma go" not in szczegoly


def test_awaria_jednego_obszaru_nie_gasi_pozostalych(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Stan 5/6: awaria pojedynczego obszaru
    (tu: sprawdzenie miejsca na dysku) nie gasi pozostałej czwórki —
    `uslugi.diagnostyka._pozycja_bezpiecznie` izoluje awarię PER OBSZAR.
    Diagnostyka, która gaśnie w całości przy jednej awarii, jest
    bezużyteczna dokładnie wtedy, gdy jest potrzebna."""
    cfg, watek = watek_gotowy

    def _dysk_padnij(cfg, *, sprawdzono_tekst):
        raise OSError("dysk niedostępny (symulacja testu)")

    monkeypatch.setattr(uslugi_diagnostyka, "_policz_pozycja_dysk", _dysk_padnij)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    assert ekran._tabela_wyniki.rowCount() == 6
    wiersze = {
        ekran._tabela_wyniki.item(w, 0).text(): ekran._tabela_wyniki.item(w, 2).text()
        for w in range(5)
    }
    assert "nie udało się sprawdzić" in wiersze["Dysk"].lower()
    # Pozostałe cztery obszary MUSZĄ zostać wypełnione realnymi danymi —
    # awaria Dysku nie ma prawa ich zgasić.
    for obszar in ("Migracje", "Automat KSeF", "Certyfikat", "Reguły"):
        assert "nie udało się sprawdzić" not in wiersze[obszar].lower()


def test_awaria_zdarzen_24h_nie_gasi_calego_ekranu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """: `zdarzenia_od` i `nieudane_operacje` czytają `dziennik_
    zdarzen` na tym samym `conn`, co „Migracje" czyta `schema_migrations`
    — nie tylko „cała baza zniknęła" może je wywrócić. Przed naprawą to
    zdanie wywalało cały `_POL_STAN` (wyjątek propagował mimo pięciu już
    policzonych `pozycje`) i ekran lądował na ogólnym oknie błędu z
    wszystkimi kaflami na „—". Dowód od strony właściciela: klika „▷
    Uruchom pełny test" i WCIĄŻ widzi tabelę sześciu obszarów oraz listę
    incydentów — tylko kafel „Zdarzenia (24h)" milczy."""
    cfg, watek = watek_gotowy

    def _zdarzenia_padnij(conn, *, od):
        raise RuntimeError("dziennik_zdarzen nieczytelny (symulacja testu)")

    monkeypatch.setattr(uslugi_diagnostyka, "zdarzenia_od", _zdarzenia_padnij)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    tekst_audyt = ekran._kafel_audyt.text().lower()
    assert "nie udało się sprawdzić" in tekst_audyt
    assert "dziennik_zdarzen nieczytelny" in tekst_audyt
    # Zmyślone "brak zdarzeń" NIE MOŻE się przecisnąć na miejsce awarii.
    assert "brak zdarzeń" not in tekst_audyt

    # Właściciel wciąż widzi resztę ekranu — sześć obszarów i incydenty.
    assert ekran._tabela_wyniki.rowCount() == 6
    obszary = {
        ekran._tabela_wyniki.item(w, 0).text() for w in range(ekran._tabela_wyniki.rowCount())
    }
    assert obszary == {"Migracje", "Automat KSeF", "Certyfikat", "Reguły", "Dysk", "Zaległe pliki"}
    assert ekran._lista_incydentow.count() == 1
    assert ekran._lista_incydentow.item(0).text() == "Brak zdarzeń w dzienniku."


def test_awaria_nieudanych_operacji_nie_gasi_calego_ekranu(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Lustrzane odbicie testu wyżej: `nieudane_operacje` pada zamiast
    `zdarzenia_od` — niezależna awaria, więc kafel „Zdarzenia (24h)"
    MUSI zostać nietknięty, a lista incydentów MUSI powiedzieć „nie
    udało się sprawdzić", nigdy zmyślone „brak zdarzeń w dzienniku"."""
    cfg, watek = watek_gotowy

    def _nieudane_padnij(conn, *, limit=50):
        raise RuntimeError("wiersz dziennika nieczytelny (symulacja testu)")

    monkeypatch.setattr(uslugi_diagnostyka, "nieudane_operacje", _nieudane_padnij)
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    assert ekran._lista_incydentow.count() == 1
    tekst_incydent = ekran._lista_incydentow.item(0).text().lower()
    assert "nie udało się sprawdzić" in tekst_incydent
    assert "wiersz dziennika nieczytelny" in tekst_incydent
    assert "brak zdarzeń" not in tekst_incydent

    assert ekran._tabela_wyniki.rowCount() == 6
    tekst_audyt = ekran._kafel_audyt.text().lower()
    assert "nie udało się sprawdzić" not in tekst_audyt
    assert "brak zdarzeń w ostatnich 24 godzinach" in tekst_audyt


# --- Stan 3 (pusty pierwotny) ------------------------------


def test_tabela_wynikow_przed_uruchomieniem_testu_ma_zdanie_nie_gola_ramke(
    qtbot, watek_gotowy
):
    """Stan 3.

    Ten ekran jest jedynym CELOWO wyjętym z kaskady `OknoGlowne.
    _odswiez_dane` (`stan_systemu` pyta Harmonogram Windows z limitem
    20 s), więc po wejściu na zakładkę tabela wyników stoi pusta dopóty,
    dopóki właściciel sam nie kliknie „Uruchom pełny test". Goła ramka
    czyta się wtedy jak „przetestowano, nic nie znaleziono" — czyli jak
    zielone `OK`, którego  zabrania wprost.

    MUTACJA-DOWOD: celem jest `_etykieta_wyniki_puste` ustawiane w
    `EkranCentrumDiagnostyka.__init__` — rozbrojenie go (pusty `QLabel`)
    ma zaczerwienić dokładnie ten test i drugi niżej."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    assert ekran._tabela_wyniki.rowCount() == 0, "kontrola pozytywna: tabela ma być pusta"
    # Stos pokazuje pustą ramkę z wyjaśnieniem, nie gołą tabelę (MUTACJA: brak
    # `setCurrentWidget(_pusty_wyniki)` w `__init__` daje tabelę bez zdania).
    assert ekran._stos_wyniki.currentWidget() is ekran._pusty_wyniki
    tekst = ekran._etykieta_wyniki_puste.text()
    assert tekst == _ZDANIE_WYNIKI_NIEURUCHOMIONE
    assert tekst != ""
    # Zdanie ma PROWADZIĆ DO AKCJI (nazwać przycisk) i wprost odmawiać
    # czytania pustki jako „w porządku".
    assert "Uruchom pełny test" in tekst
    assert "wszystko w porządku" in tekst


def test_zdanie_stanu_3_znika_po_biegu_i_wraca_po_zmianie_podmiotu(
    qtbot, watek_gotowy, pomost_zadan
):
    """Druga połowa kontraktu stanu 3: zdanie ma zniknąć, gdy tabela
    naprawdę coś pokazuje, i WRÓCIĆ po przełączeniu podmiotu — bo wtedy
    wyniki dotyczą bazy, której na ekranie już nie ma, a nowej nikt nie
    zlecił (ten ekran nie jest odświeżany kaskadą).

    MUTACJA-DOWOD: cele to `_etykieta_wyniki_puste.setText("")` w
    `_pokaz_stan` i `.setText(_ZDANIE_WYNIKI_NIEURUCHOMIONE)` w
    `_podmiot_zmieniony`."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumDiagnostyka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, diagnostyka_modul._POL_STAN, timeout=20000):
        ekran._przycisk_test.click()

    assert ekran._tabela_wyniki.rowCount() == 6
    assert ekran._stos_wyniki.currentWidget() is ekran._tabela_wyniki
    assert ekran._etykieta_wyniki_puste.text() == "", "zdanie stanu 3 zostało nad pełną tabelą"
    assert ekran._lista_incydentow.count() == 1

    ekran._podmiot_zmieniony("inny-podmiot")

    # Wynik poprzedniego podmiotu znika z każdego obszaru: stos, tabela,
    # lista incydentów i cztery kafle wracają do „—”.
    assert ekran._stos_wyniki.currentWidget() is ekran._pusty_wyniki
    assert ekran._tabela_wyniki.rowCount() == 0
    assert ekran._etykieta_wyniki_puste.text() == _ZDANIE_WYNIKI_NIEURUCHOMIONE
    assert ekran._lista_incydentow.count() == 0
    assert ekran._kafel_automat.text() == "Automat pobierania KSeF: —"
    assert ekran._kafel_certyfikat.text() == "Certyfikat KSeF: —"
    assert ekran._kafel_haslo.text() == "Format zapisu hasła .p12: —"
    assert ekran._kafel_audyt.text() == "Zdarzenia (24h): —"
