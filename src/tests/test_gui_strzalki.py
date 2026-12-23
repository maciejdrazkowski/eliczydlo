"""Strzałki krokowe `QSpinBox`, `QDoubleSpinBox`, `QDateEdit` i szewron `QComboBox` w arkuszu.

Qt rysuje grot przycisku w arkuszu tylko z obrazu (`::up-arrow` z `image`). Przycisk
bez własnego obramowania i tła dostaje ramkę 3D z systemu, a grot bez obrazka znika
albo wychodzi jako kreska (zrzut pola „Rok" w PIT-36L).

Test nie czyta tekstu arkusza jako dowodu. Renderuje pole przez `grab()` i liczy
piksele koloru strzałki w prostokącie, który Qt sam wylicza dla podkontrolki
(`subControlRect`). Dzięki temu nie zależy od liczb wpisanych w teście.

Zapadki:
- arkusz odwołuje się wyłącznie do bezwzględnej ścieżki do `gui/zasoby/`,
- pliki SVG strzałek istnieją i mają kolor z tokenów `styl.py`,
- strzałka jest widoczna w spoczynku, po najechaniu i w stanie wygaszonym.
Po najechaniu test najpierw sprawdza, że tło przycisku zmieniło się na `AKCENT_TLO`.
Dopiero wtedy wiadomo, że stan `:hover` naprawdę zadziałał.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QSpinBox,
    QStyle,
    QStyleOptionComboBox,
    QStyleOptionSpinBox,
    QWidget,
)

from eliczydlo.gui import styl

pytestmark = pytest.mark.gui

#: Najmniej pikseli koloru strzałki w jej prostokącie. Grot to kreska 2 px w polu
#: 8 × 8, więc w pełnym kryciu ma kilkanaście pikseli; 4 zostawia margines na antyaliasing.
MIN_PIKSELI_STRZALKI = 4
#: Tolerancja na kanał. Rdzeń kreski ma dokładny kolor tokenu, brzegi są rozmyte.
TOLERANCJA_KANALU = 12

PLIKI_STRZALEK = (
    "strzalka-gora.svg",
    "strzalka-dol.svg",
    "strzalka-gora-wygaszona.svg",
    "strzalka-dol-wygaszona.svg",
)

_POLA_LICZBOWE = [
    pytest.param(QSpinBox, id="QSpinBox"),
    pytest.param(QDoubleSpinBox, id="QDoubleSpinBox"),
    pytest.param(QDateEdit, id="QDateEdit"),
]
_PODKONTROLKI_KROKU = [
    pytest.param(QStyle.SubControl.SC_SpinBoxUp, id="gora"),
    pytest.param(QStyle.SubControl.SC_SpinBoxDown, id="dol"),
]


@pytest.fixture
def arkusz_programu(qapp):
    """Arkusz programu na czas testu. Poprzedni arkusz wraca po nim, bo `qapp` jest wspólny."""
    poprzedni = qapp.styleSheet()
    qapp.setStyleSheet(styl.arkusz())
    yield
    qapp.setStyleSheet(poprzedni)


def _pole(klasa: type[QAbstractSpinBox]) -> QAbstractSpinBox:
    pole = klasa()
    if isinstance(pole, QDateEdit):
        # Tak jak w programie (`ryczalt.py`, `profile_podatkowe.py`): pole daty z kalendarzem.
        pole.setCalendarPopup(True)
    return pole


def _pokaz(qtbot, pole: QWidget) -> None:
    qtbot.addWidget(pole)
    pole.setFixedSize(QSize(220, styl.WYSOKOSC_KONTROLKI))
    pole.show()
    qtbot.waitExposed(pole)


def _prostokat_kroku(pole: QAbstractSpinBox, podkontrola: QStyle.SubControl) -> QRect:
    opcje = QStyleOptionSpinBox()
    opcje.initFrom(pole)
    opcje.buttonSymbols = pole.buttonSymbols()
    opcje.stepEnabled = pole.stepEnabled()
    opcje.frame = True
    opcje.subControls = QStyle.SubControl.SC_All
    return pole.style().subControlRect(
        QStyle.ComplexControl.CC_SpinBox, opcje, podkontrola, pole
    )


def _prostokat_szewronu(pole: QComboBox) -> QRect:
    opcje = QStyleOptionComboBox()
    pole.initStyleOption(opcje)
    return pole.style().subControlRect(
        QStyle.ComplexControl.CC_ComboBox,
        opcje,
        QStyle.SubControl.SC_ComboBoxArrow,
        pole,
    )


def _obraz(pole: QWidget) -> QImage:
    return pole.grab().toImage()


def _zgodny(piksel: QColor, wzor: QColor) -> bool:
    return (
        piksel.alpha() >= 250
        and abs(piksel.red() - wzor.red()) <= TOLERANCJA_KANALU
        and abs(piksel.green() - wzor.green()) <= TOLERANCJA_KANALU
        and abs(piksel.blue() - wzor.blue()) <= TOLERANCJA_KANALU
    )


def _ile_pikseli(obraz: QImage, prostokat: QRect, kolor: str) -> int:
    """Liczba pikseli o kolorze `kolor` w `prostokat` podanym we współrzędnych widżetu."""
    skala = obraz.devicePixelRatio()
    wzor = QColor(kolor)
    x0 = int(prostokat.left() * skala)
    y0 = int(prostokat.top() * skala)
    x1 = min(obraz.width(), int((prostokat.right() + 1) * skala))
    y1 = min(obraz.height(), int((prostokat.bottom() + 1) * skala))
    return sum(
        1
        for y in range(y0, y1)
        for x in range(x0, x1)
        if _zgodny(obraz.pixelColor(x, y), wzor)
    )


@pytest.mark.parametrize("klasa", _POLA_LICZBOWE)
@pytest.mark.parametrize("podkontrola", _PODKONTROLKI_KROKU)
def test_strzalka_kroku_widoczna_w_spoczynku(qtbot, arkusz_programu, klasa, podkontrola):
    pole = _pole(klasa)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_kroku(pole, podkontrola)
    assert prostokat.width() > 0 and prostokat.height() > 0

    obraz = _obraz(pole)

    assert _ile_pikseli(obraz, prostokat, styl.TEKST) >= MIN_PIKSELI_STRZALKI


@pytest.mark.parametrize("klasa", _POLA_LICZBOWE)
@pytest.mark.parametrize("podkontrola", _PODKONTROLKI_KROKU)
def test_strzalka_kroku_widoczna_po_najechaniu(qtbot, arkusz_programu, klasa, podkontrola):
    pole = _pole(klasa)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_kroku(pole, podkontrola)
    assert _ile_pikseli(_obraz(pole), prostokat, styl.AKCENT_TLO) == 0

    qtbot.mouseMove(pole, prostokat.center())
    obraz = _obraz(pole)

    assert _ile_pikseli(obraz, prostokat, styl.AKCENT_TLO) >= MIN_PIKSELI_STRZALKI, (
        "najazd nie zmienił tła przycisku, więc stan :hover się nie włączył"
    )
    assert _ile_pikseli(obraz, prostokat, styl.TEKST) >= MIN_PIKSELI_STRZALKI


@pytest.mark.parametrize("klasa", _POLA_LICZBOWE)
@pytest.mark.parametrize("podkontrola", _PODKONTROLKI_KROKU)
def test_strzalka_kroku_wygaszona_gdy_pole_wylaczone(qtbot, arkusz_programu, klasa, podkontrola):
    pole = _pole(klasa)
    pole.setEnabled(False)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_kroku(pole, podkontrola)

    obraz = _obraz(pole)

    assert _ile_pikseli(obraz, prostokat, styl.TEKST_WYGASZONY) >= MIN_PIKSELI_STRZALKI
    assert _ile_pikseli(obraz, prostokat, styl.TEKST) == 0


@pytest.mark.parametrize("wlaczone", [True, False], ids=["aktywna", "wylaczona"])
def test_szewron_listy_widoczny(qtbot, arkusz_programu, wlaczone):
    pole = QComboBox()
    pole.addItems(["NIP 1122003023"])
    pole.setEnabled(wlaczone)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_szewronu(pole)
    assert prostokat.width() > 0 and prostokat.height() > 0

    obraz = _obraz(pole)

    kolor = styl.TEKST if wlaczone else styl.TEKST_WYGASZONY
    assert _ile_pikseli(obraz, prostokat, kolor) >= MIN_PIKSELI_STRZALKI


def test_arkusz_odwoluje_sie_do_bezwzglednej_sciezki_svg():
    katalog = Path(styl.KATALOG_ZASOBOW)
    assert katalog.is_absolute()
    for nazwa in PLIKI_STRZALEK:
        assert (katalog / nazwa).is_file(), nazwa

    odwolania = re.findall(r'url\("([^"]+)"\)', styl.arkusz())

    assert odwolania, "arkusz nie odwołuje się do żadnego obrazka strzałki"
    for odwolanie in odwolania:
        assert odwolanie.startswith(styl.KATALOG_ZASOBOW + "/"), odwolanie
        assert odwolanie.endswith(".svg"), odwolanie


@pytest.mark.parametrize(
    ("plik", "token"),
    [
        ("strzalka-gora.svg", "TEKST"),
        ("strzalka-dol.svg", "TEKST"),
        ("strzalka-gora-wygaszona.svg", "TEKST_WYGASZONY"),
        ("strzalka-dol-wygaszona.svg", "TEKST_WYGASZONY"),
    ],
)
def test_svg_strzalki_ma_kolor_tokenu(plik, token):
    """Kolor w pliku SVG to wartość tokenu z `styl.py`. Test pilnuje, żeby się nie rozjechały."""
    tresc = (Path(styl.KATALOG_ZASOBOW) / plik).read_text(encoding="utf-8")

    kolory = [k.upper() for k in re.findall(r'stroke="(#[0-9A-Fa-f]{6})"', tresc)]

    assert kolory == [getattr(styl, token).upper()]
