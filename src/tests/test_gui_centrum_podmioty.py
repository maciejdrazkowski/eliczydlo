"""Ekran „Centrum systemu > Podmioty".
`QT_QPA_PLATFORM=offscreen` ustawione domyślnie w `conftest.py`."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from datetime import date

import pytest

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui.screens import centrum_podmioty as podmioty_modul
from eliczydlo.gui.screens.centrum_podmioty import EkranCentrumPodmioty
from eliczydlo.gui.watek_bazy import WatekBazy
from tests.conftest import NIP_TESTOWY

#: Realna szerokość, jaką `_stos_ekranow` (`okno_glowne.py`) daje KAŻDEMU
#: ekranowi przy oknie 1180x820 (1180 − 252 `SZEROKOSC_NAWIGACJI` =
#: 928) — ten sam budżet i to samo źródło co `test_gui_budzet_1180.py`
#: (zakres worker-ewidencje, nie duplikuję importu między plikami
#: różnych workerów — sama stała jest tam też zresztą wpisana dwukrotnie,
#: to ustalona konwencja tego repo).
_SZEROKOSC_STOSU_EKRANOW = 928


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
            "ksef": {"srodowisko_domyslne": "test"},
            "podatki": {},
            "jpk": {},
        },
    )


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów NAŁOŻONY na aplikację, jak `gui.aplikacja.uruchom`
    zaraz po utworzeniu `QApplication`. Bez tego `minimumSizeHint` kłamie
    — ograniczenia (odstępy, min-width) żyją w QSS, patrz docstring
    modułu `test_gui_budzet_1180.py`, pułapka 1."""
    from eliczydlo.gui import styl as styl_modul

    qapp.setStyleSheet(styl_modul.arkusz())
    yield qapp
    qapp.setStyleSheet("")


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


def test_odswiez_pokazuje_jeden_wiersz_podmiotu(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumPodmioty(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podmioty_modul._POL_OPIS, timeout=5000):
        ekran.odswiez()

    assert ekran._tabela.rowCount() == 1
    komorka_nazwa = ekran._tabela.item(0, 0)
    komorka_nip = ekran._tabela.item(0, 1)
    # `QTableWidget.item` zwraca `None`, gdy komórka nie została
    # ustawiona — asercja WPROST, żeby ewentualny brak wpisu dał czytelny
    # `AssertionError`, a nie `AttributeError: 'NoneType' has no .text`.
    assert komorka_nazwa is not None
    assert komorka_nip is not None
    assert komorka_nazwa.text() == "Testowa Firma"
    assert komorka_nip.text() == NIP_TESTOWY
    assert ekran._etykieta_liczba.text() == "Podmiotów w tej bazie: 1"


def test_przycisk_dodaj_podmiot_jest_czynny(qtbot, watek_gotowy):
    """Przycisk `+ Dodaj podmiot` jest czynny, a jego podpowiedź nie mówi o blokadzie.

    Przełącznik podmiotu w oknie i przycisk `+ Dodaj podmiot` są dopuszczone.

    Co dokładnie robi przycisk: pokazuje procedurę `eliczydlo podmiot
    zaloz` zamiast prowadzić ją w oknie. To sprawdza
    `test_gui_przelacznik_podmiotu.py::test_przycisk_dodaj_podmiot_jest_czynny_i_pokazuje_procedure`."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumPodmioty(cfg, watek)
    qtbot.addWidget(ekran)

    assert ekran._przycisk_dodaj.isEnabled()
    assert "podmiot zaloz" in ekran._przycisk_dodaj.toolTip()


def test_zmiana_podmiotu_czysci_ekran_natychmiast(qtbot, watek_gotowy, pomost_zadan):
    cfg, watek = watek_gotowy
    ekran = EkranCentrumPodmioty(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podmioty_modul._POL_OPIS, timeout=5000):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 1

    ekran._podmiot_zmieniony(NIP_TESTOWY)

    assert ekran._tabela.rowCount() == 0
    assert ekran._etykieta_liczba.text() == "Podmiotów w tej bazie: —"


def test_miesci_sie_w_budzecie_szerokosci_po_wczytaniu_danych(
    qtbot, watek_gotowy, pomost_zadan, arkusz
):
    """`minimumSizeHint.width`
    tego ekranu PRZED wczytaniem danych mieściła się w budżecie (851 px),
    ale PO wczytaniu (`_pokaz_opis`) rosła do 951 px — 23 px ponad budżet
    928 px (1180 − 252 `SZEROKOSC_NAWIGACJI`, patrz `_SZEROKOSC_STOSU_
    EKRANOW` wyżej). Winowajcy (3/3 biegi
    deterministyczne): `QLabel` tytułu ekranu (`minimumSizeHint`=394 px,
    bo `QLabel` bez zawijania podaje szerokość CAŁEGO tekstu) i etykieta
    „Plik bazy: …" (`minimumSizeHint`=262 px — `setWordWrap(True)` na
    ścieżce Windows bez spacji łamie WYŁĄCZNIE po ukośnikach wstecznych,
    więc minimum to i tak najdłuższy segment ścieżki). Test mierzy
    `EkranCentrumPodmioty` DOKŁADNIE w tym stanie, w którym regres się
    ujawnił — Z realnie wczytanymi danymi, nie zaraz po konstrukcji —
    bo `test_gui_budzet_1180.py` (zakres worker-ewidencje, cztery inne
    ekrany) tej luki nie łapał.

    Mutacyjnie zweryfikowane (ręcznie, poza tym testem): tymczasowe
    podniesienie `_SZEROKOSC_TYTULU_MIN`/`_SZEROKOSC_SCIEZKI_MIN` w
    `centrum_podmioty.py` do wartości > 928 czerwieni ten test."""
    cfg, watek = watek_gotowy
    ekran = EkranCentrumPodmioty(cfg, watek)
    qtbot.addWidget(ekran)

    with pomost_zadan.czekaj_na(qtbot, podmioty_modul._POL_OPIS, timeout=5000):
        ekran.odswiez()
    assert ekran._tabela.rowCount() == 1, (
        "dane nie wczytały się — test mierzyłby stan sprzed regresu, nie "
        "ten, w którym się on ujawnił"
    )

    szer = ekran.minimumSizeHint().width()
    assert szer <= _SZEROKOSC_STOSU_EKRANOW, (
        f"EkranCentrumPodmioty.minimumSizeHint().width()={szer} PO "
        f"wczytaniu danych przekracza budżet stosu "
        f"{_SZEROKOSC_STOSU_EKRANOW} px"
    )
