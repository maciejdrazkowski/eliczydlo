"""Kolumna z treścią w wąskim panelu: tabele helperami ekranów, które przed zmianą
rozciągały jedną kolumnę (`ResizeMode.Stretch`).

Kolumna rozciągana zwija się do zera, gdy pozostałe kolumny (dopasowane do treści)
są szersze niż panel: wtedy Qt nie ma z czego jej dać. Dlatego kolumny nie są
rozciągane, a nadmiar przewija się w bok (wzorzec `screens/historia.py`).

Test buduje tabelę helperem ekranu, umieszcza ją w kontenerze o szerokości panelu
i sprawdza, że kolumna z treścią ma szerokość, przy której jej tekst się mieści.
Kontener nie rośnie, więc gdyby kolumna znowu była rozciągana, zwinęłaby się i test
by spadł."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QTableWidgetItem, QVBoxLayout, QWidget

from eliczydlo.gui import styl
from eliczydlo.gui.screens import import_historii, rozliczenie_roczne

#: Szerokość wąskiego panelu (kontener tabeli). Mniejsza od sumy kolumn z treścią
#: w obu tabelach poniżej, więc rozciągana kolumna zwinęłaby się do zera.
SZEROKOSC_WASKIEGO_PANELU = 290
#: Szerokość stosu ekranów przy oknie 1180 px (1180 − 252 nawigacji), patrz `test_gui_budzet_1180.py`.
SZEROKOSC_STOSU_EKRANOW = 928


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów nałożony tak jak w `gui.aplikacja.uruchom`: od niego zależą
    paddingi komórek i nagłówków, a więc szerokości, które sprawdza test."""
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _w_kontenerze(qtbot, tabela, szerokosc: int) -> QWidget:
    kontener = QWidget()
    uklad = QVBoxLayout(kontener)
    uklad.setContentsMargins(0, 0, 0, 0)
    uklad.addWidget(tabela)
    kontener.resize(szerokosc, 400)
    qtbot.addWidget(kontener)
    kontener.show()
    qtbot.waitExposed(kontener)
    return kontener


def _wypelnij_wiersz(tabela, wartosci: tuple[str, ...]) -> None:
    tabela.setRowCount(1)
    for kolumna, wartosc in enumerate(wartosci):
        tabela.setItem(0, kolumna, QTableWidgetItem(wartosc))


def _sprawdz_tresc_widoczna(tabela, kolumna: int, tekst: str) -> None:
    """Komórka ma `text + 2 × ODSTEP_M` (padding z `QTableView::item`). Kolumna dostała
    co najmniej tyle, więc tekst się mieści i nie jest ucinany do zera."""
    potrzebne = tabela.fontMetrics().horizontalAdvance(tekst) + 2 * styl.ODSTEP_M
    dostala = tabela.horizontalHeader().sectionSize(kolumna)
    assert dostala >= potrzebne, (
        f"kolumna {kolumna} ma {dostala} px, a tekst {tekst!r} potrzebuje {potrzebne} px"
    )


@pytest.mark.parametrize(
    "szerokosc", [SZEROKOSC_WASKIEGO_PANELU, SZEROKOSC_STOSU_EKRANOW], ids=["waski-panel", "stos-1180"]
)
def test_tabela_strat_ostatnia_kolumna_ma_szerokosc_tresci(qtbot, arkusz, szerokosc):
    """Dziewięć kolumn strat: nagłówki „Najwyżej za wybrany rok…” same przekraczają
    panel. Przy rozciąganej ostatniej kolumnie „Odliczenia” zwinęłyby się do zera."""
    tabela = rozliczenie_roczne._tabela(rozliczenie_roczne._KOLUMNY_STRAT)
    wartosci = (
        "1",
        "2024",
        "1 000,00 zł",
        "Strata z 2024",
        "0,00 zł",
        "1 000,00 zł",
        "500,00 zł",
        "500,00 zł",
        "Odliczono w 2026 r. z zasad art. 9 ust. 3",
    )
    _wypelnij_wiersz(tabela, wartosci)
    _w_kontenerze(qtbot, tabela, szerokosc)

    _sprawdz_tresc_widoczna(tabela, len(wartosci) - 1, wartosci[-1])


@pytest.mark.parametrize(
    "szerokosc", [SZEROKOSC_WASKIEGO_PANELU, SZEROKOSC_STOSU_EKRANOW], ids=["waski-panel", "stos-1180"]
)
def test_podglad_importu_ostatnia_kolumna_ma_szerokosc_tresci(qtbot, arkusz, szerokosc):
    """Podgląd importu: „Plik” i „Nabywca” są długie. Ostatnia kolumna „Szczegół” ma
    dostać szerokość swojej treści, a nie resztę panelu, który przy takich kolumnach jest za wąski."""
    tabela = import_historii._tabela(import_historii._NAGLOWKI_PODGLADU)
    wartosci = (
        "faktura-zakup-2026-12-garaz-remont.xml",
        "Nowa",
        "FV/2026/12/000123",
        "2026-12-10",
        "Przykładowa Spółka z ograniczoną odpowiedzialnością",
        "1 000,00",
        "230,00",
        "1 230,00",
        "Stawka 23 %, zgodna z rejestrem",
    )
    _wypelnij_wiersz(tabela, wartosci)
    _w_kontenerze(qtbot, tabela, szerokosc)

    _sprawdz_tresc_widoczna(tabela, len(wartosci) - 1, wartosci[-1])
