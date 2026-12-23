"""Okno 1180x820 z nałożonym arkuszem: pozycja otwartego ekranu jest w widoku
paska nawigacji, a podpowiedź pola „Okres” w Skrzynce nie jest ucinana.

Przed poprawką `NawigacjaBoczna` zaznaczała pozycję, ale nie przewijała
obszaru, w którym leży górne drzewo (jego wysokość jest równa zawartości, więc
własnego przewijania nie ma). Ekran otwarty przyciskiem z innego ekranu mógł
mieć swoją pozycję pod dolną krawędzią paska.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

import shutil
from datetime import date

from PySide6.QtCore import QRect
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionFrame

from eliczydlo.core import db
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import styl
from eliczydlo.gui.okno_glowne import OknoGlowne
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów nałożony na aplikację PRZED zbudowaniem okna: ograniczenia
    odstępów i szerokości żyją w `styl.qss`, bez nich pomiar kłamie."""
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _cfg(tmp_path) -> Konfiguracja:
    dane = {
        "baza": {"migracja_przy_starcie": True},
        "harmonogram": {"system": "schtasks"},
        "firma": {"nazwa": "Testowa Firma", "nip": "1111111111", "forma_prawna": "jdg"},
        "podatnik": {"imie": "Jan", "nazwisko": "Testowy"},
        "dzialalnosc": {"data_rozpoczecia": date(2026, 7, 14)},
        "sciezki": {"eksport": "eksport"},
        "ksef": {"srodowisko_domyslne": "test"},
        "podatki": {},
        "jpk": {},
    }
    return Konfiguracja(katalog_glowny=tmp_path, dane_surowe=dane)


@pytest.fixture(scope="module")
def szablon_bazy(tmp_path_factory):
    sciezka = tmp_path_factory.mktemp("szablon_nawigacji") / "szablon.db"
    conn = db.polacz(sciezka)
    try:
        db.migruj(conn)
    finally:
        conn.close()
    return sciezka


@pytest.fixture
def okno_1180(qtbot, arkusz, tmp_path, szablon_bazy):
    """Pełne okno z nawigacją w rozmiarze minimalnym 1180x820, już pokazane."""
    cfg = _cfg(tmp_path)
    shutil.copyfile(szablon_bazy, tmp_path / "test.db")
    watek = WatekBazy(cfg, tmp_path / "test.db")
    with qtbot.waitSignal(watek.gotowy, timeout=5000):
        watek.start()
    okno = OknoGlowne(cfg, watek, StanAplikacji(rok_domyslny=2026, srodowisko_domyslne="test"))
    qtbot.addWidget(okno)
    okno.resize(1180, 820)
    okno.show()
    qtbot.waitExposed(okno)
    yield okno
    watek.zatrzymaj()
    watek.wait()


def _pozycja_w_widoku(nawigacja, numer: int) -> bool:
    """Prostokąt pozycji `numer` mieści się w obszarze, który ją pokazuje:
    w przewijanym obszarze dla górnego drzewa, a w pasku dla przypiętego dolnego."""
    element = nawigacja._elementy[numer]
    drzewo = element.treeWidget()
    prostokat = drzewo.visualItemRect(element)
    if drzewo is nawigacja._gorne:
        obszar = nawigacja._przewijanie.viewport()
    else:
        obszar = nawigacja
    poczatek = drzewo.viewport().mapTo(obszar, prostokat.topLeft())
    return obszar.rect().contains(QRect(poczatek, prostokat.size()))


def test_kazda_pozycja_nawigacji_jest_w_widoku_po_otwarciu_ekranu(qtbot, okno_1180):
    """Otwarcie ekranu z kodu (tak jak robi to przycisk na innym ekranie) ma
    pokazać jego pozycję, także gdy jest na końcu przewijanej listy. Sprawdzane
    są wszystkie pozycje, w tym ostatnia z kodu, czyli `Ustawienia`."""
    okno = okno_1180
    nawigacja = okno._nawigacja
    ostatnia = nawigacja.count() - 1
    niewidoczne = []
    for numer in range(nawigacja.count()):
        nawigacja.setCurrentRow(numer)
        qtbot.wait(10)
        if not _pozycja_w_widoku(nawigacja, numer):
            niewidoczne.append(nawigacja.item(numer).text())
    assert not niewidoczne, f"pozycje poza widokiem paska przy 1180x820: {niewidoczne}"
    assert nawigacja.currentRow() == ostatnia
    assert _pozycja_w_widoku(nawigacja, ostatnia)


def _miejsce_na_tekst_w_polu(pole: QLineEdit) -> int:
    """Szerokość, na której QLineEdit rysuje tekst i podpowiedź: obszar treści bez
    ramki, pomniejszony o 2 px marginesu z każdej strony (tak rysuje QLineEdit)."""
    opcja = QStyleOptionFrame()
    opcja.initFrom(pole)
    opcja.rect = pole.rect()
    opcja.lineWidth = pole.style().pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth, opcja, pole)
    obszar = pole.style().subElementRect(QStyle.SubElement.SE_LineEditContents, opcja, pole)
    return obszar.width() - 4


def test_podpowiedz_okresu_w_skrzynce_miesci_sie_w_polu_przy_1180(qtbot, okno_1180):
    okno = okno_1180
    okno._nawigacja.setCurrentRow(okno._numer_ekranu["skrzynka"])
    qtbot.wait(10)
    pole = okno._ekran_skrzynka._pole_okres
    assert pole.isVisible()
    tekst = pole.placeholderText()
    assert tekst, "pole okresu ma mieć podpowiedź wskazującą format"
    szerokosc_tekstu = QFontMetrics(pole.font()).horizontalAdvance(tekst)
    assert szerokosc_tekstu <= _miejsce_na_tekst_w_polu(pole), (
        f"podpowiedź {tekst!r} ma {szerokosc_tekstu} px, pole zostawia "
        f"{_miejsce_na_tekst_w_polu(pole)} px"
    )
