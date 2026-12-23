"""Strzałki krokowe `QSpinBox`, `QDoubleSpinBox` oraz szewron `QComboBox` i pola daty w arkuszu.

Qt rysuje grot przycisku w arkuszu tylko z obrazu (`::up-arrow` z `image`). Przycisk
bez własnego obramowania i tła dostaje ramkę 3D z systemu, a grot bez obrazka znika
albo wychodzi jako kreska.

Test nie czyta tekstu arkusza jako dowodu. Renderuje pole przez `grab()` i liczy
piksele koloru strzałki w prostokącie, który Qt sam wylicza dla podkontrolki
(`subControlRect`). Dzięki temu nie zależy od liczb wpisanych w teście.

Pole daty z kalendarzem Qt rysuje jak listę rozwijaną, więc jego szewron liczy się
prostokątem `CC_ComboBox`, a nie `CC_SpinBox`. Pole daty nie ma strzałek krokowych.

Zapadki:
- arkusz odwołuje się wyłącznie do bezwzględnej ścieżki do `gui/zasoby/`,
- pliki SVG strzałek istnieją i mają kolor z tokenów `styl.py`,
- strzałka pola liczbowego jest widoczna w spoczynku, po najechaniu i w stanie wygaszonym,
- na minimum strzałka w dół jest wygaszona, a w górę nie,
- szewron pola daty stoi przy prawej krawędzi i w tym samym miejscu co szewron listy.

Najazd: test najpierw przesuwa kursor poza przycisk i mierzy tło `AKCENT_TLO`, dopiero
potem najeżdża na przycisk. Tło ma urosnąć co najmniej o połowę powierzchni przycisku,
więc drobny brzeg obramowania o zbliżonym kolorze tego nie spełni. Dopiero wtedy
wiadomo, że stan `:hover` naprawdę zadziałał.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")

from PySide6.QtCore import QDate, QRect, QSize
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
    return klasa()


def _ustaw_srodek(pole: QSpinBox | QDoubleSpinBox) -> None:
    """Wartość ze środka zakresu: obie strzałki są wtedy aktywne, żadna nie jest wygaszona."""
    pole.setValue(pole.minimum() + (pole.maximum() - pole.minimum()) // 2)


def _pole_daty(wlaczone: bool) -> QDateEdit:
    """Pole daty tak jak w programie: z kalendarzem, bo każde pole daty go ma."""
    pole = QDateEdit(QDate.currentDate())
    pole.setCalendarPopup(True)
    pole.setEnabled(wlaczone)
    return pole


def _pole_z_szewronem(klasa: type[QComboBox] | type[QDateEdit], wlaczone: bool) -> QWidget:
    if klasa is QComboBox:
        pole = QComboBox()
        pole.addItems(["NIP 1122003023"])
        pole.setEnabled(wlaczone)
        return pole
    return _pole_daty(wlaczone)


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


def _prostokat_szewronu(pole: QWidget) -> QRect:
    """Szewron liczony dla `CC_ComboBox`: tak Qt rysuje zarówno listę, jak i pole daty."""
    opcje = QStyleOptionComboBox()
    if isinstance(pole, QComboBox):
        pole.initStyleOption(opcje)
    else:
        # Pole daty nie ma `initStyleOption` dla listy. Ustawiamy to, co listy ustawiają
        # same: stan z widżetu, ramkę i edytowalne pole (pole daty ma edytowalny tekst).
        opcje.initFrom(pole)
        opcje.frame = True
        opcje.editable = True
        opcje.subControls = QStyle.SubControl.SC_All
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


def _piksele_koloru(obraz: QImage, prostokat: QRect, kolor: str) -> list[tuple[int, int]]:
    """Współrzędne pikseli o kolorze `kolor` w `prostokat` podanym we współrzędnych widżetu.
    Zwracane współrzędne są fizyczne, czyli w pikselach obrazu."""
    skala = obraz.devicePixelRatio()
    wzor = QColor(kolor)
    x0 = int(prostokat.left() * skala)
    y0 = int(prostokat.top() * skala)
    x1 = min(obraz.width(), int((prostokat.right() + 1) * skala))
    y1 = min(obraz.height(), int((prostokat.bottom() + 1) * skala))
    return [
        (x, y)
        for y in range(y0, y1)
        for x in range(x0, x1)
        if _zgodny(obraz.pixelColor(x, y), wzor)
    ]


def _ile_pikseli(obraz: QImage, prostokat: QRect, kolor: str) -> int:
    """Liczba pikseli o kolorze `kolor` w `prostokat` podanym we współrzędnych widżetu."""
    return len(_piksele_koloru(obraz, prostokat, kolor))


def _srodek_x_strzalki(pole: QWidget, prostokat: QRect, kolor: str) -> float:
    """Środek strzałki w pikselach widżetu, liczony z pikseli koloru strzałki."""
    obraz = _obraz(pole)
    punkty = _piksele_koloru(obraz, prostokat, kolor)
    assert len(punkty) >= MIN_PIKSELI_STRZALKI, "strzałka nie jest narysowana w swoim prostokącie"
    xs = [x for x, _ in punkty]
    return (min(xs) + max(xs)) / 2 / obraz.devicePixelRatio()


@pytest.mark.parametrize("klasa", _POLA_LICZBOWE)
@pytest.mark.parametrize("podkontrola", _PODKONTROLKI_KROKU)
def test_strzalka_kroku_widoczna_w_spoczynku(qtbot, arkusz_programu, klasa, podkontrola):
    """Sprawdza, że grot jest narysowany. Nie sprawdza kształtu ramki ani grota:
    tę regresję łapie test najazdu, który wymaga zmiany tła przycisku i widocznego grota po najechaniu."""
    pole = _pole(klasa)
    _ustaw_srodek(pole)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_kroku(pole, podkontrola)
    assert prostokat.width() > 0 and prostokat.height() > 0

    obraz = _obraz(pole)

    assert _ile_pikseli(obraz, prostokat, styl.TEKST) >= MIN_PIKSELI_STRZALKI


@pytest.mark.parametrize("klasa", _POLA_LICZBOWE)
@pytest.mark.parametrize("podkontrola", _PODKONTROLKI_KROKU)
def test_strzalka_kroku_widoczna_po_najechaniu(qtbot, arkusz_programu, klasa, podkontrola):
    pole = _pole(klasa)
    _ustaw_srodek(pole)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_kroku(pole, podkontrola)
    # Kursor najpierw stoi poza przyciskami: bez tego widżet może zostać z najechanym
    # stanem po poprzednim teście, a pomiar „przed” byłby zawyżony.
    qtbot.mouseMove(pole, pole.rect().center())
    przed = _ile_pikseli(_obraz(pole), prostokat, styl.AKCENT_TLO)

    qtbot.mouseMove(pole, prostokat.center())
    obraz = _obraz(pole)

    po = _ile_pikseli(obraz, prostokat, styl.AKCENT_TLO)
    powierzchnia = prostokat.width() * prostokat.height() * obraz.devicePixelRatio() ** 2
    assert po - przed >= powierzchnia / 2, (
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


@pytest.mark.parametrize("klasa", _POLA_LICZBOWE)
def test_na_minimum_strzalka_w_dol_wygaszona_a_w_gore_nie(qtbot, arkusz_programu, klasa):
    pole = _pole(klasa)
    pole.setValue(pole.minimum())
    _pokaz(qtbot, pole)
    obraz = _obraz(pole)

    dol = _prostokat_kroku(pole, QStyle.SubControl.SC_SpinBoxDown)
    assert _ile_pikseli(obraz, dol, styl.TEKST_WYGASZONY) >= MIN_PIKSELI_STRZALKI
    assert _ile_pikseli(obraz, dol, styl.TEKST) == 0

    gora = _prostokat_kroku(pole, QStyle.SubControl.SC_SpinBoxUp)
    assert _ile_pikseli(obraz, gora, styl.TEKST) >= MIN_PIKSELI_STRZALKI
    assert _ile_pikseli(obraz, gora, styl.TEKST_WYGASZONY) == 0


@pytest.mark.parametrize("klasa", [QComboBox, QDateEdit], ids=["lista", "data"])
@pytest.mark.parametrize("wlaczone", [True, False], ids=["aktywna", "wylaczona"])
def test_szewron_widoczny_i_przy_prawej_krawedzi(qtbot, arkusz_programu, klasa, wlaczone):
    pole = _pole_z_szewronem(klasa, wlaczone)
    _pokaz(qtbot, pole)
    prostokat = _prostokat_szewronu(pole)
    assert prostokat.width() > 0 and prostokat.height() > 0
    # Ramka (1 px, przy fokusie 2 px) i włączne `right()` dają 2 albo 3 px do krawędzi.
    assert pole.width() - prostokat.right() <= 3, "szewron nie stoi przy prawej krawędzi"

    kolor = styl.TEKST if wlaczone else styl.TEKST_WYGASZONY
    assert _ile_pikseli(_obraz(pole), prostokat, kolor) >= MIN_PIKSELI_STRZALKI


@pytest.mark.parametrize("wlaczone", [True, False], ids=["aktywna", "wylaczona"])
def test_szewron_daty_stoi_jak_szewron_listy(qtbot, arkusz_programu, wlaczone):
    """Pole daty i lista tej samej szerokości mają szewron w tym samym miejscu, z tolerancją 1 px."""
    lista = _pole_z_szewronem(QComboBox, wlaczone)
    data = _pole_z_szewronem(QDateEdit, wlaczone)
    _pokaz(qtbot, lista)
    _pokaz(qtbot, data)

    kolor = styl.TEKST if wlaczone else styl.TEKST_WYGASZONY
    x_listy = _srodek_x_strzalki(lista, _prostokat_szewronu(lista), kolor)
    x_daty = _srodek_x_strzalki(data, _prostokat_szewronu(data), kolor)

    assert abs(x_daty - x_listy) <= 1, (x_daty, x_listy)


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
