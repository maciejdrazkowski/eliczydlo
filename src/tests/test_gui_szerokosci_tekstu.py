"""Szerokości kolumn z tekstem o ZNANEJ najdłuższej wartości mieszczą tę wartość.

Każdy przypadek mierzy `QFontMetrics` na tabeli zbudowanej tak jak w programie
(`powloka.zastosuj_wyglad_tabeli`) z realnym arkuszem stylów i czcionką, a
szerokość czyta z modułu ekranu. Ten sam wzorzec co asercje o Terminie,
Zadaniu i Kategorii w `test_gui_skrzynka.py`.

Test nie obejmuje kolumn, których treść nie ma znanej górnej długości
(nazwy kontrahentów, treść dekretów, nazwy towarów, kwoty z danych). Dla
nich nie ma czego zmierzyć bez danych, a zgadnięty limit byłby kłamstwem.
Lista tych kolumn jest w raporcie `szerokosci.md`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QApplication, QTableWidget

from eliczydlo.gui import styl
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli
from eliczydlo.gui.screens import remanenty as modul_remanentow
from eliczydlo.gui.screens import skrzynka as modul_skrzynki

#: (opis, szerokość w px, najdłuższa znana wartość kolumny). Wartości są z
#: kodu, nie z pomiaru: „Rozliczenie miesiąca” z `uslugi.skrzynka` (najdłuższe
#: źródło pozycji), „Do zatwierdzenia” z `uslugi.skrzynka.KATEGORIE`,
#: „Średnia” z `PozycjaSkrzynki.waga_napis`, data z `kpir.widok.WierszRemanentu.data`
#: (`YYYY-MM-DD`), „Początkowy” z `klienci.polecenia._TYP_REMANENTU_ETYKIETA`.
PRZYPADKI = (
    (
        "skrzynka: Źródło",
        modul_skrzynki._SZEROKOSC_KOLUMNY[2],
        "Rozliczenie miesiąca",
    ),
    (
        "skrzynka: Kategoria",
        modul_skrzynki._SZEROKOSC_KOLUMNY[3],
        "Do zatwierdzenia",
    ),
    (
        "skrzynka: Waga",
        modul_skrzynki._SZEROKOSC_KOLUMNY[4],
        "Średnia",
    ),
    (
        "remanenty: Data",
        modul_remanentow._SZEROKOSC_DATY,
        "2026-12-28",
    ),
    (
        "remanenty: Typ",
        modul_remanentow._SZEROKOSC_TYPU,
        "Początkowy",
    ),
)


@pytest.mark.parametrize(
    ("opis", "szerokosc", "tekst"),
    PRZYPADKI,
    ids=[przypadek[0] for przypadek in PRZYPADKI],
)
def test_kolumna_miesci_najdluzsza_znana_wartosc(qtbot, opis, szerokosc, tekst):
    """Komórka z najdłuższą znaną wartością mieści się w kolumnie z zapasem
    2×`ODSTEP_M` (padding `QTableView::item` w arkuszu). Komunikat podaje
    potrzebną szerokość, żeby poprawka nie zgadywała."""
    app = QApplication.instance()
    poprzedni_arkusz = app.styleSheet()
    app.setStyleSheet(styl.arkusz())
    try:
        tabela = QTableWidget(1, 1)
        zastosuj_wyglad_tabeli(tabela)
        qtbot.addWidget(tabela)
        tabela.show()
        qtbot.waitExposed(tabela)
        potrzebne = tabela.fontMetrics().horizontalAdvance(tekst) + 2 * styl.ODSTEP_M
        assert szerokosc >= potrzebne, (
            f"{opis}: kolumna ma {szerokosc} px, „{tekst}” potrzebuje {potrzebne} px"
        )
    finally:
        app.setStyleSheet(poprzedni_arkusz)
