"""Okno przez prawdziwy wątek bazy: ekran faktur zaliczkowych (lista zaliczek bez przychodu) i Skrzynka
(przycisk „Pokaż zapisane daty”).

Oba ekrany zlecają odczyt przez `wyslij`, a wątek bazy woła adapter jako `f(cfg, conn, ..., kontekst=...)`.
Adapter bez tych argumentów kończy się TypeError w pomoście błędów, a nie wynikiem, więc testy sprawdzają
wynik i brak błędu na pomoście, nie stan kontrolek.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens.faktury_zaliczkowe import _POL_LISTA, EkranFakturyZaliczkowej
from eliczydlo.gui.screens.skrzynka import _POL_ZDARZENIA_WPISANE, EkranSkrzynka
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.klienci import polecenia
from tests.stare_fikstury import kontekst_testowy, oznacz_podmiot


def _cfg(tmp_path: Path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1122003017", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy", "data_urodzenia": date(1990, 1, 1)},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport", "biezace": "biezace", "baza_danych": "test.db"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {"kod_urzedu_skarbowego": "0202"},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


def _watek(qtbot, tmp_path: Path, pomost_zadan, *, przed_startem=None) -> tuple[Konfiguracja, WatekBazy]:
    """Świeża baza z właścicielem; `przed_startem(cfg, conn)` zapisuje dane, zanim wątek przejmie bazę."""
    cfg = _cfg(tmp_path)
    conn = db.polacz(cfg.sciezka("baza_danych"))
    db.migruj(conn)
    oznacz_podmiot(conn)
    if przed_startem is not None:
        przed_startem(cfg, conn)
    conn.close()

    watek = WatekBazy(cfg, cfg.sciezka("baza_danych"))
    pomost_zadan.sledz(watek)
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    return cfg, watek


@pytest.fixture
def zamknij_watek():
    watki: list[WatekBazy] = []
    yield watki
    for watek in watki:
        watek.zatrzymaj()
        watek.wait()


def test_ekran_zaliczek_czyta_liste_przez_watek_bazy_bez_bledu(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """JDG na KPiR: ekran zleca listę zaliczek bez przychodu. Pusta baza daje pustą listę, a nie TypeError."""
    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan)
    zamknij_watek.append(watek)
    ekran = EkranFakturyZaliczkowej(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, _POL_LISTA):
        ekran._odswiez_zaliczki()

    assert not [blad for blad in pomost_zadan.bledy if blad[0] == _POL_LISTA]
    wyniki = [wynik for id_polecenia, wynik in pomost_zadan.wyniki if id_polecenia == _POL_LISTA]
    assert [list(wynik) for wynik in wyniki] == [[]]


def test_pokaz_zapisane_daty_czyta_liste_przez_watek_bazy(qtbot, tmp_path, pomost_zadan, zamknij_watek):
    """Skrzynka: „Pokaż zapisane daty” czyta zdarzenia z numerami wpisów. Zapisana data wpis_krs
    trafia na listę do wycofania, a wątek nie zgłasza błędu."""

    def zapisz_date(cfg: Konfiguracja, conn) -> None:
        polecenia.zapisz_zdarzenie_podmiotu(
            cfg, conn, rodzaj="wpis_krs", data=date(2026, 3, 1), kontekst=kontekst_testowy("test skrzynki")
        )

    cfg, watek = _watek(qtbot, tmp_path, pomost_zadan, przed_startem=zapisz_date)
    zamknij_watek.append(watek)
    ekran = EkranSkrzynka(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, _POL_ZDARZENIA_WPISANE):
        ekran._pokaz_zapisane_zdarzenia()

    assert not [blad for blad in pomost_zadan.bledy if blad[0] == _POL_ZDARZENIA_WPISANE]
    assert ekran._wycofanie_wybor.count() == 1
    assert ekran._wycofanie_wybor.itemText(0) == "wpis_krs z 2026-03-01"
