"""Części układu dla wąskiego okna: zawijany rząd, zawijane pole wyboru, ekran w przewijaniu."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea, QWidget

from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany, napis_zawijany, uklad_przewijany

_ZDANIE = "Spółka zatrudnia na umowę o pracę co najmniej trzy osoby w przeliczeniu na pełne etaty. " * 5


def _rzad(qtbot, ile: int) -> tuple[QWidget, list[QPushButton]]:
    ramka = QWidget()
    qtbot.addWidget(ramka)
    rzad = RzadZawijany(ramka)
    przyciski = []
    for i in range(ile):
        przycisk = QPushButton(f"Przycisk {i}")
        przycisk.setFixedSize(100, 30)
        rzad.addWidget(przycisk)
        przyciski.append(przycisk)
    rzad.addStretch()
    rzad.setSpacing(10)
    return ramka, przyciski


def test_rzad_przenosi_przyciski_do_nastepnej_linii(qtbot):
    # Szerokość 320 px: 100 + 10 + 100 + 10 + 100 = 320, więc trzy przyciski w linii, a siedem daje trzy linie.
    # Wysokość: 3 × 30 + 2 × 10 = 110 px.
    ramka, przyciski = _rzad(qtbot, 7)
    ramka.resize(320, 200)
    ramka.show()

    assert [(p.x(), p.y()) for p in przyciski] == [
        (0, 0), (110, 0), (220, 0), (0, 40), (110, 40), (220, 40), (0, 80),
    ]
    assert ramka.layout().heightForWidth(320) == 110
    assert ramka.minimumSizeHint().width() == 100


def test_rzad_pomija_ukryty_przycisk(qtbot):
    ramka, przyciski = _rzad(qtbot, 3)
    przyciski[1].hide()
    ramka.resize(320, 200)
    ramka.show()

    assert (przyciski[2].x(), przyciski[2].y()) == (110, 0)


def test_pole_wyboru_zawija_napis_i_klika_sie_w_kazdej_linii(qtbot):
    pole = PoleWyboruZawijane(_ZDANIE)
    qtbot.addWidget(pole)
    assert pole.minimumSizeHint().width() < 400
    assert pole.heightForWidth(400) > pole.heightForWidth(2000)

    pole.resize(400, pole.heightForWidth(400))
    pole.show()
    qtbot.mouseClick(pole, Qt.MouseButton.LeftButton, pos=QPoint(200, pole.height() - 5))
    assert pole.isChecked()


def test_wysoki_ekran_przewija_sie_zamiast_rosnac(qtbot):
    ekran = QWidget()
    qtbot.addWidget(ekran)
    uklad = uklad_przewijany(ekran)
    for _ in range(100):
        uklad.addWidget(QLabel("wiersz"))
    uklad.addWidget(napis_zawijany(_ZDANIE))
    ekran.resize(500, 300)
    ekran.show()

    assert (ekran.width(), ekran.height()) == (500, 300)
    przewijanie = ekran.findChild(QScrollArea, "ekran_przewijanie")
    assert przewijanie.verticalScrollBar().maximum() > 0
    assert przewijanie.horizontalScrollBar().maximum() == 0
