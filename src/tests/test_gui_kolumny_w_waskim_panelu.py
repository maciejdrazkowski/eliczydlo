"""Kolumny tabel w wąskim i szerokim panelu. Sprawdzany jest skutek w polu tabeli.

Dwie reguły:

1. Granica szerokości (`styl.SZEROKOSC_KOLUMNY_TABELI_MAKS`, ustawiana w
   `powloka.zastosuj_wyglad_tabeli`): kolumna z dłuższą treścią ma najwyżej tę
   szerokość, a pełny tekst daje podpowiedź komórki. Własna podpowiedź komórki
   ma pierwszeństwo.
2. Kolumna rozciągana (`ResizeMode.Stretch`) bierze resztę panelu, więc kolumny
   za nią zostają w polu tabeli. Tak jest w zestawieniu rocznym CIT („Kwota” za
   „Tytułem”) i w kontroli miesiąca („Działanie” za „Problemem”).

Testy kolumn za rozciąganą sprawdzają, czy kolumna mieści się w polu tabeli, a nie
jaki ma tryb. Pozostałe testy budują tabelę helperem ekranu, umieszczają ją w
kontenerze o szerokości panelu i sprawdzają, że kolumna z treścią nie jest ucięta
poniżej swojej treści, a najwyżej do granicy."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6", reason="test GUI wymaga PySide6 (extras `gui`)")
pytestmark = pytest.mark.gui

from PySide6.QtWidgets import QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from eliczydlo.gui import powloka, styl
from eliczydlo.gui.screens import cit, import_historii, rozliczenie_roczne, zamkniecia

#: Szerokość wąskiego panelu (kontener tabeli). Mniejsza od sumy kolumn z treścią
#: w tabelach poniżej, więc tabela przewija się w bok.
SZEROKOSC_WASKIEGO_PANELU = 290
#: Szerokość stosu ekranów przy oknie 1180 px (1180 − 252 nawigacji), patrz `test_gui_budzet_1180.py`.
SZEROKOSC_STOSU_EKRANOW = 928

#: Tekst dłuższy niż granica kolumny w każdej rozdzielczości testu.
DLUGI_TEKST = "Zdanie wyliczone z kartoteki, z podstawą prawną i źródłem danych: " * 6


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
    tyle, ile treść potrzebuje, albo najwyżej granicę `SZEROKOSC_KOLUMNY_TABELI_MAKS`.
    Powyżej granicy tekst jest ucięty, a pełną wartość daje podpowiedź komórki."""
    potrzebne = tabela.fontMetrics().horizontalAdvance(tekst) + 2 * styl.ODSTEP_M
    dostala = tabela.horizontalHeader().sectionSize(kolumna)
    assert dostala >= min(potrzebne, styl.SZEROKOSC_KOLUMNY_TABELI_MAKS), (
        f"kolumna {kolumna} ma {dostala} px, a tekst {tekst!r} potrzebuje {potrzebne} px "
        f"(granica {styl.SZEROKOSC_KOLUMNY_TABELI_MAKS} px)"
    )


def _sprawdz_w_polu(tabela, kolumna: int) -> None:
    """Prawa krawędź kolumny mieści się w widocznym polu tabeli."""
    prawa = tabela.columnViewportPosition(kolumna) + tabela.horizontalHeader().sectionSize(kolumna)
    pole = tabela.viewport().width()
    assert prawa <= pole, f"kolumna {kolumna} kończy się na {prawa} px, a pole tabeli ma {pole} px"


@pytest.mark.parametrize(
    "szerokosc", [SZEROKOSC_WASKIEGO_PANELU, SZEROKOSC_STOSU_EKRANOW], ids=["waski-panel", "stos-1180"]
)
def test_tabela_strat_ostatnia_kolumna_ma_szerokosc_tresci(qtbot, arkusz, szerokosc):
    """Dziewięć kolumn strat, nagłówki same są szersze od panelu. Ostatnia kolumna
    „Odliczenia” jest dopasowana do treści, najwyżej do granicy, więc tekst się mieści
    albo jest ucięty z podpowiedzią."""
    tabela = rozliczenie_roczne._tabela(rozliczenie_roczne._KOLUMNY_STRAT, rozciagana=None)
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
    """Podgląd importu: „Plik” i „Nabywca” są długie. Ostatnia kolumna „Szczegół”
    jest dopasowana do treści, najwyżej do granicy."""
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


def test_kwota_zestawienia_rocznego_cit_w_polu_przy_928(qtbot, arkusz):
    """Zestawienie roczne CIT, 928 px, długi „Tytuł”: „Kwota” (kolumna 2) mieści się
    w polu tabeli. „Tytuł” jest rozciągany i bierze resztę panelu. Test sprawdza
    skutek (kolumna w polu), a nie tryb kolumny."""
    tabela = cit._nowa_tabela(cit._NAGLOWKI_ROCZNE, kolumna_rozciagliwa=1)
    _wypelnij_wiersz(tabela, ("3", DLUGI_TEKST, "1 234 567,89 zł"))
    _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    _sprawdz_w_polu(tabela, 2)


def test_dlugi_tekst_ma_granice_szerokosci_i_pelna_podpowiedz(qtbot, arkusz):
    """Kolumna dopasowana do treści z długim tekstem ma dokładnie granicę z
    `styl.SZEROKOSC_KOLUMNY_TABELI_MAKS`, a podpowiedź komórki zwraca cały tekst.
    Tabela dostaje delegata z `powloka`, a nie własny `setToolTip`."""
    tabela = QTableWidget(1, 2)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    _wypelnij_wiersz(tabela, (DLUGI_TEKST, "1,00 zł"))
    _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    assert tabela.horizontalHeader().sectionSize(0) == styl.SZEROKOSC_KOLUMNY_TABELI_MAKS
    assert powloka.podpowiedz_obcietej_komorki(tabela, tabela.model().index(0, 0)) == DLUGI_TEKST
    assert isinstance(tabela.itemDelegate(), powloka._DelegatKomorek)


def test_krotki_tekst_nie_dostaje_podpowiedzi(qtbot, arkusz):
    """Tekst mieszczący się w kolumnie nie ma podpowiedzi z pełną treścią."""
    tabela = QTableWidget(1, 1)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    _wypelnij_wiersz(tabela, ("12,00 zł",))
    _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    assert powloka.podpowiedz_obcietej_komorki(tabela, tabela.model().index(0, 0)) is None


def test_wlasna_podpowiedz_komorki_ma_pierwszenstwo(qtbot, arkusz):
    """Komórka ucięta przez granicę, która ma własną podpowiedź (`ToolTipRole`),
    zachowuje ją: funkcja zwraca None i nie nadpisuje tekstu ekranu."""
    tabela = QTableWidget(1, 1)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    _wypelnij_wiersz(tabela, (DLUGI_TEKST,))
    tabela.item(0, 0).setToolTip("Własna podpowiedź komórki")
    _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    assert tabela.horizontalHeader().sectionSize(0) == styl.SZEROKOSC_KOLUMNY_TABELI_MAKS
    assert powloka.podpowiedz_obcietej_komorki(tabela, tabela.model().index(0, 0)) is None


def test_nazwa_remanentu_ma_szerokosc_przy_pustym_wierszu(qtbot, arkusz):
    """Formularz remanentu: kolumna „Nazwa” ma stałą szerokość także wtedy, gdy nie
    ma jeszcze żadnego wiersza. Dopasowana do treści miałaby tylko szerokość nagłówka."""
    tabela = zamkniecia._nowa_tabela_pozycji_remanentu()
    qtbot.addWidget(tabela)

    assert tabela.rowCount() == 0
    assert (
        tabela.horizontalHeader().sectionSize(zamkniecia._INDEKS_REM_NAZWA)
        == zamkniecia._SZEROKOSC_NAZWY_REMANENTU
    )
