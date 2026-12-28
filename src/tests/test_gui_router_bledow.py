"""`RouterBledow` (naprawa: jeden błąd domenowy pokazywał cztery-pięć
identycznych okien komunikatu, bo `OknoGlowne`, `EkranSrodkiTrwale`,
`EkranFakturyZakupu`, `EkranKontrahenci` i `KreatorFakturyDialog` łączyły
się z `WatekBazy.blad` naraz i bezwarunkowo — patrz `gui/README.md`,
sekcja "Wzorzec błędów").

Test buduje PRAWDZIWE `OknoGlowne` (wszystkie dziewięć ekranów, wszystkie
rejestracje w `watek.router_bledow` z ich konstruktorów) i liczy
wywołania `QMessageBox.exec` (ten sam wzorzec podmiany co
`test_gui_podatki.py`/`test_gui_vat_jpk.py`) dla trzech scenariuszy z
zakresu naprawy:

1. Błąd polecenia zleconego przez otwarty (aktualnie widoczny) ekran.
2. Błąd polecenia, którego id nie rozpoznaje żaden ekran — musi się
   pokazać przez odbiorcę ostatniej instancji (`OknoGlowne`), nie zniknąć
   bez śladu.
3. Błąd polecenia zleconego przez ekran A, podczas gdy użytkownik ma
   otwarty ekran B — ekran A żyje nadal (`QStackedWidget` tylko ukrywa
   widget, nie niszczy go), więc jego rejestracja w routerze wciąż
   obowiązuje.

W każdym z trzech przypadków oczekiwany wynik jest ten sam: DOKŁADNIE
jedno okno."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest
import tomlkit
from PySide6.QtWidgets import QMessageBox

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.screens.kontrahenci import _POL_SPRAWDZ
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {
            "nazwa": "Testowa Firma",
            "nip": "1111111111",
            "forma_prawna": "jdg",
        },
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        # `sciezki.baza_danych` NIE jest tu pominięta świadomie:
        # to jedyny klucz configu, którego program wymaga PRZED
        # skonstruowaniem `WatekBazy` (`gui/aplikacja.py`,
        # `cfg.sciezka("baza_danych")`) — realny użytkownik nie może
        # dotrzeć do `OknoGlowne` bez niego, więc jego brak tutaj był
        # artefaktem tego testu (ten fixture podaje `WatekBazy` gotową
        # ścieżkę `tmp_path / "test.db"` z pominięciem `cfg.sciezka`),
        # nie stanem, jaki może zobaczyć właściciel firmy. Kontrastuje to
        # celowo z brakiem sekcji `[backup]` niżej w tym pliku, którego TEN
        # test NIE dopisuje — to jest prawdziwy stan świeżej instalacji
        # i to właśnie na nim ten plik
        # sprawdza, że `EkranCentrumBackup` przeżywa go bez okna błędu.
        "sciezki": {"eksport": "eksport", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    # Program nie startuje bez `config.toml` na dysku (`aplikacja.py` czyta go pierwszy), więc scena zapisuje ten
    # sam plik. Bez niego ekran firmy przy otwarciu okna zgłasza „konfiguracja.nieczytelny”.
    (tmp_path / "config.toml").write_text(tomlkit.dumps(dane), encoding="utf-8")
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture
def watek_gotowy(qtbot, tmp_path, pomost_zadan):
    cfg = _cfg(tmp_path)
    watek = WatekBazy(cfg, tmp_path / "test.db")
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    yield cfg, watek
    watek.zatrzymaj()
    watek.wait()


def _polecenie_z_bledem(cfg, conn, *, kontekst) -> None:
    raise ValueError("błąd testowy — sprawdzenie routera błędów")


def _licz_okna(monkeypatch) -> list[str]:
    wywolania: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "exec", lambda self: wywolania.append(self.text()) or QMessageBox.StandardButton.Ok
    )
    return wywolania


def test_blad_wlasnego_polecenia_otwartego_ekranu_pokazuje_dokladnie_jedno_okno(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Scenariusz 1: błąd polecenia zleconego przez ekran, który jest
    aktualnie otwarty (widoczny) — `EkranKontrahenci` na `_POL_SPRAWDZ`."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    ekran = okno._ekran_kontrahenci
    okno._pokaz_ekran("kontrahenci")
    assert okno._stos_ekranow.currentWidget() is ekran
    ekran._ustaw_zajety(True)
    assert not ekran._przycisk_sprawdz.isEnabled()

    wywolania = _licz_okna(monkeypatch)

    with pomost_zadan.czekaj_na_blad(qtbot, _POL_SPRAWDZ):
        watek.wykonaj(_POL_SPRAWDZ, _polecenie_z_bledem)
    qtbot.waitUntil(lambda: len(wywolania) >= 1, timeout=5000)

    assert len(wywolania) == 1
    assert ekran._przycisk_sprawdz.isEnabled(), "błąd ma odblokować ekran, który wysłał polecenie"


def test_blad_bez_wlasciciela_pokazuje_dokladnie_jedno_okno_z_okna_glownego(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Scenariusz 2: `id_polecenia`, którego nie rozpoznaje żaden ekran
    (literówka, ekran jeszcze niedopisany do routera) — MUSI się pokazać
    przez odbiorcę ostatniej instancji (`OknoGlowne.ustaw_domyslnego`),
    dokładnie raz. Cisza byłaby gorsza niż duplikat okna."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)

    wywolania = _licz_okna(monkeypatch)

    with pomost_zadan.czekaj_na_blad(qtbot, "id_polecenia_ktorego_nikt_nie_rozpoznaje"):
        watek.wykonaj("id_polecenia_ktorego_nikt_nie_rozpoznaje", _polecenie_z_bledem)
    qtbot.waitUntil(lambda: len(wywolania) >= 1, timeout=5000)

    assert len(wywolania) == 1


def test_blad_ekranu_a_gdy_widoczny_jest_ekran_b_pokazuje_dokladnie_jedno_okno(
    qtbot, watek_gotowy, pomost_zadan, monkeypatch
):
    """Scenariusz 3: błąd polecenia zleconego przez ekran A (Kontrahenci),
    podczas gdy użytkownik przełączył się na ekran B (Podatki). Ekran A
    nie jest zniszczony (`QStackedWidget` tylko go ukrywa) — jego
    rejestracja w `router_bledow` wciąż obowiązuje, więc nadal dokładnie
    jedno okno, mimo że ekran A nie jest teraz widoczny."""
    cfg, watek = watek_gotowy
    stan = StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test")
    okno = OknoGlowne(cfg, watek, stan)
    qtbot.addWidget(okno)
    ekran_a = okno._ekran_kontrahenci
    okno._pokaz_ekran("podatki")
    assert okno._stos_ekranow.currentWidget() is okno._ekran_podatki
    ekran_a._ustaw_zajety(True)
    assert not ekran_a._przycisk_sprawdz.isEnabled()

    wywolania = _licz_okna(monkeypatch)

    with pomost_zadan.czekaj_na_blad(qtbot, _POL_SPRAWDZ):
        watek.wykonaj(_POL_SPRAWDZ, _polecenie_z_bledem)
    qtbot.waitUntil(lambda: len(wywolania) >= 1, timeout=5000)

    assert len(wywolania) == 1
    assert ekran_a._przycisk_sprawdz.isEnabled(), "ekran A ma się odblokować mimo ukrycia"
