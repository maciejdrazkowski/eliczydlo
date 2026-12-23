"""Szerokości kolumn tabel w wąskim i szerokim panelu. Sprawdzany jest skutek w polu tabeli.

- Kolumna z treścią (kwota, data, numer) ma szerokość swojej treści, najwyżej do granicy
  `styl.SZEROKOSC_KOLUMNY_TABELI_MAKS` ustawianej w `powloka.zastosuj_wyglad_tabeli`.
  Tekst dłuższy niż granica jest ucięty, a pełną wartość daje podpowiedź komórki.
  Własna podpowiedź komórki ma pierwszeństwo.
- Kolumna rozciągana (`ResizeMode.Stretch`: „Tytuł”, „Opis”) zajmuje resztę pola po wszystkich
  pozostałych, więc kolumny z treścią zostają w polu, także te za nią.

Testy kwot sprawdzają szerokość kolumny (cała kwota mieści się bez wielokropka), a testy
kolumn za rozciąganą sprawdzają, że kolumna leży w polu tabeli."""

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
#: Kwota z pełnym zapisem, jaki wpisuje zestawienie CIT-8.
KWOTA_DUZA = "1 234 567,89 zł"


@pytest.fixture
def arkusz(qapp):
    """Arkusz stylów nałożony tak jak w `gui.aplikacja.uruchom`: od niego zależą
    paddingi komórek i nagłówków, a więc szerokości, które sprawdza test."""
    qapp.setStyleSheet(styl.arkusz())
    yield qapp
    qapp.setStyleSheet("")


def _w_kontenerze(qtbot, tabela, szerokosc: int) -> QWidget:
    """Kontener o zadanej szerokości. Wołający trzyma zwrócony kontener do końca testu
    (zmienna, `del` na końcu): bez tego PySide usuwa kontener razem z tabelą."""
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
    kontener = _w_kontenerze(qtbot, tabela, szerokosc)

    _sprawdz_tresc_widoczna(tabela, len(wartosci) - 1, wartosci[-1])
    del kontener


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
    kontener = _w_kontenerze(qtbot, tabela, szerokosc)

    _sprawdz_tresc_widoczna(tabela, len(wartosci) - 1, wartosci[-1])
    del kontener


def test_kwota_zestawienia_rocznego_cit_ma_cala_szerokosc_przy_928(qtbot, arkusz):
    """Zestawienie roczne CIT, 928 px, długi „Tytuł” (rozciągany). Kwota (kolumna 2) ma
    szerokość swojej treści: cała kwota się mieści bez wielokropka i jest w polu tabeli."""
    tabela = cit._nowa_tabela(cit._NAGLOWKI_ROCZNE, kolumna_rozciagliwa=1)
    wartosci = ("3", DLUGI_TEKST, KWOTA_DUZA)
    _wypelnij_wiersz(tabela, wartosci)
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    _sprawdz_tresc_widoczna(tabela, 2, KWOTA_DUZA)
    _sprawdz_w_polu(tabela, 2)
    del kontener


def test_roznice_cit_kwota_ma_cala_szerokosc_a_opis_zostaje_w_polu_przy_928(qtbot, arkusz):
    """Ewidencja różnic CIT, 928 px: kwota (kolumna 1) ma szerokość treści i mieści się
    cała. „Opis” (kolumna 4) jest rozciągany, a kolumna „Podstawa prawna” za nim zostaje
    w polu tabeli."""
    tabela = cit._nowa_tabela(cit._NAGLOWKI_ROZNICE, kolumna_rozciagliwa=4)
    wartosci = ("2026-03-15", KWOTA_DUZA, "zwiększa", "stały", DLUGI_TEKST, "art. 16 ust. 1 pkt 3 ustawy o CIT")
    _wypelnij_wiersz(tabela, wartosci)
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    _sprawdz_tresc_widoczna(tabela, 1, KWOTA_DUZA)
    _sprawdz_w_polu(tabela, 4)
    _sprawdz_w_polu(tabela, 5)
    del kontener


def test_dlugi_tekst_ma_granice_szerokosci_i_pelna_podpowiedz(qtbot, arkusz):
    """Kolumna dopasowana do treści z długim tekstem ma dokładnie granicę z
    `styl.SZEROKOSC_KOLUMNY_TABELI_MAKS`, a podpowiedź komórki zwraca cały tekst.
    Tabela dostaje delegata z `powloka`, a nie własny `setToolTip`."""
    tabela = QTableWidget(1, 2)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    _wypelnij_wiersz(tabela, (DLUGI_TEKST, "1,00 zł"))
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    assert tabela.horizontalHeader().sectionSize(0) == styl.SZEROKOSC_KOLUMNY_TABELI_MAKS
    assert powloka.podpowiedz_obcietej_komorki(tabela, tabela.model().index(0, 0)) == DLUGI_TEKST
    assert isinstance(tabela.itemDelegate(), powloka._DelegatKomorek)
    del kontener


def test_krotki_tekst_nie_dostaje_podpowiedzi(qtbot, arkusz):
    """Tekst mieszczący się w kolumnie nie ma podpowiedzi z pełną treścią."""
    tabela = QTableWidget(1, 1)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    _wypelnij_wiersz(tabela, ("12,00 zł",))
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    assert powloka.podpowiedz_obcietej_komorki(tabela, tabela.model().index(0, 0)) is None
    del kontener


def test_podpowiedz_na_granicy_szerokosci(qtbot, arkusz):
    """Tekst dokładnie tak szeroki jak kolumna nie jest ucięty, a o jeden piksel węższa
    kolumna już tak: podpowiedź pojawia się dopiero przy ucięciu."""
    tabela = QTableWidget(1, 1)
    powloka.zastosuj_wyglad_tabeli(tabela)
    naglowek = tabela.horizontalHeader()
    naglowek.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
    tekst = "Kwota zapłaty brutto 1 234,56 zł"
    _wypelnij_wiersz(tabela, (tekst,))
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    indeks = tabela.model().index(0, 0)
    potrzebna = tabela.sizeHintForIndex(indeks).width()
    naglowek.resizeSection(0, potrzebna)
    assert powloka.podpowiedz_obcietej_komorki(tabela, indeks) is None
    naglowek.resizeSection(0, potrzebna - 1)
    assert powloka.podpowiedz_obcietej_komorki(tabela, indeks) == tekst
    del kontener


def test_podpowiedz_dla_tekstu_wielowierszowego(qtbot, arkusz):
    """Tekst w czterech liniach nie mieści się w wierszu tabeli (44 px), choć każda linia
    mieściłaby się w szerokości kolumny. Dostaje podpowiedź z całym tekstem.

    Precondycja sprawdza, że Qt liczy wysokość wielu linii w `sizeHintForIndex`; gdyby
    tego nie robił, test pokaże to wprost, a nie zaliczy po cichu."""
    tabela = QTableWidget(1, 1)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    tekst = "pierwsza linia\ndruga linia\ntrzecia linia\nczwarta linia"
    _wypelnij_wiersz(tabela, (tekst,))
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    indeks = tabela.model().index(0, 0)
    assert tabela.sizeHintForIndex(indeks).height() > tabela.visualRect(indeks).height()
    assert powloka.podpowiedz_obcietej_komorki(tabela, indeks) == tekst
    del kontener


def test_wlasna_podpowiedz_komorki_ma_pierwszenstwo(qtbot, arkusz):
    """Komórka ucięta przez granicę, która ma własną podpowiedź (`ToolTipRole`),
    zachowuje ją: funkcja zwraca None i nie nadpisuje tekstu ekranu."""
    tabela = QTableWidget(1, 1)
    powloka.zastosuj_wyglad_tabeli(tabela)
    tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    _wypelnij_wiersz(tabela, (DLUGI_TEKST,))
    tabela.item(0, 0).setToolTip("Własna podpowiedź komórki")
    kontener = _w_kontenerze(qtbot, tabela, SZEROKOSC_STOSU_EKRANOW)

    assert tabela.horizontalHeader().sectionSize(0) == styl.SZEROKOSC_KOLUMNY_TABELI_MAKS
    assert powloka.podpowiedz_obcietej_komorki(tabela, tabela.model().index(0, 0)) is None
    del kontener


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
