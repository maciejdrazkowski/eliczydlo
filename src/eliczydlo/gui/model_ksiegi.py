"""`QAbstractTableModel` dla ekranu Księga.

TYLKO DO ODCZYTU — w każdym miesiącu, również otwartym (:
"Widok księgi jest z założenia tylko do odczytu [...] Zmiana wpisu to
osobne, nazwane polecenie"). `flags` celowo NIE dokłada
`Qt.ItemIsEditable` do żadnej komórki, w żadnym wierszu — nie ma
wyjątku nawet dla kolumny 3 (nr KSeF) w, bo uzupełnienie numeru KSeF
to osobne polecenie z ekranu Faktury/KSeF (+), nie edycja komórki
tabeli.

Dane wejściowe (`kpir.widok.WierszKpir`) już niosą gotowe `Decimal` —
ten model formatuje je na napisy WYŁĄCZNIE przez `core.kwoty.formatuj_kwote`
(domena), nigdy nie liczy ani nie zaokrągla sam (gui/**
nie importuje `decimal`, test architektury reguła 3 to wymusza
mechanicznie)."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor, QFontDatabase

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import styl
from eliczydlo.kpir.kolumny import KOLUMNY
from eliczydlo.kpir.widok import WierszKpir

#: Nagłówki tabeli (pełne, do podpowiedzi `Qt.ToolTipRole` —
#: raportu wizualnego "wada 1": nic z brzmienia rozporządzenia nie może
#: zniknąć, więc pełna nazwa zostaje dostępna pod kursorem): 19 kolumn
#: KPIR + dwie sumy narastająco dołożone przez GUI wyłącznie jako
#: PREZENTACJA gotowych wartości z
#: `WierszKpir.przychod_narastajaco`/`koszty_narastajaco` — same sumy są
#: policzone w `kpir.widok` (domena), nie tutaj.
_NAGLOWKI: tuple[str, ...] = tuple(k.nazwa for k in KOLUMNY) + (
    "Przychód narastająco",
    "Koszty narastająco",
)

#: Nagłówki skrócone (`Qt.DisplayRole`) — numer kolumny KPIR + skrót z
#: domeny (`kpir.kolumny.Kolumna.skrot`), żeby nagłówek mieścił się w
#: całości i nie obcinał się w środku wyrazu (raport wizualny, wada 1).
#: Dwie sumy narastająco nie mają numeru KPIR (to dodatek GUI, nie
#: kolumna wzoru), skrót zostaje więc lokalny.
_NAGLOWKI_KROTKIE: tuple[str, ...] = tuple(
    f"{k.nr}. {k.skrot}" for k in KOLUMNY
) + ("Przych. narastająco", "Koszty narast.")

_KOLOR_ZAMKNIETY_TLO = QColor(styl.POWIERZCHNIA)

_LICZBA_KOLUMN = len(_NAGLOWKI)

#: Indeksy kolumn z kwotami (kol. 9-16 i 18 wzoru KPIR + dwie sumy
#: narastająco; kol. 17 "wolna" jest zawsze pusta, więc pomijamy).
#: Kwoty wyrównane do prawej, cyframi o stałej szerokości (raport
#: wizualny, wada 1, pkt 3).
_INDEKSY_KWOT = frozenset({8, 9, 10, 11, 12, 13, 14, 15, 17, 19, 20})


def _czcionka_kwot() -> object:
    # Leniwie — `QFontDatabase.systemFont` wymaga istniejącej
    # `QApplication`, a ten moduł bywa importowany podczas zbierania
    # testów, zanim `qtbot` ją utworzy.
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)


def _pusty_gdy_none(wartosc: object) -> str:
    return "" if wartosc is None else str(wartosc)


class ModelKsiegi(QAbstractTableModel):
    def __init__(self, wiersze: tuple[WierszKpir, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple[WierszKpir, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def wiersz(self, indeks: int) -> WierszKpir | None:
        """`WierszKpir` źródłowy dla wiersza tabeli — panel szczegółów
        (`screens/ksiega.py`) czyta stąd pełny obiekt zamiast składać go
        z powrotem z tekstu komórek, wzorem `ModelSrodkiTrwale.wiersz`.

        `indeks` poza zakresem zwraca `None`, nie rzuca
        `IndexError` — `ksiega.py` (panel szczegółów) woła to z
        `QItemSelectionModel.currentRow`, który po `beginResetModel`/
        `endResetModel` (np. zmiana roku w trakcie zaznaczenia) potrafi
        chwilowo wskazywać wiersz, którego już nie ma."""
        if 0 <= indeks < len(self._wiersze):
            return self._wiersze[indeks]
        return None

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802 — nazwa metody z Qt
        if parent.isValid():
            return 0
        return len(self._wiersze)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return _LICZBA_KOLUMN

    def headerData(self, sekcja, orientacja, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientacja != Qt.Orientation.Horizontal:
            if rola == Qt.ItemDataRole.DisplayRole:
                return str(sekcja + 1)
            return None
        # Nagłówek pokazuje skrót z numerem kolumny KPIR (mieści się w
        # całości — raport wizualny, wada 1), pełne brzmienie z
        # rozporządzenia zostaje dostępne w podpowiedzi.
        if rola == Qt.ItemDataRole.DisplayRole:
            return _NAGLOWKI_KROTKIE[sekcja]
        if rola == Qt.ItemDataRole.ToolTipRole:
            return _NAGLOWKI[sekcja]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex):  # noqa: N802
        # CELOWO bez Qt.ItemIsEditable — patrz docstring modułu.
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def _wartosc_komorki(self, wiersz: WierszKpir, kolumna: int) -> str:
        # Indeksy 0-18 odpowiadają kolumnom 1-19 wzoru KPIR (`_NAGLOWKI`
        # zaczyna się od `k.nazwa for k in KOLUMNY`, w tej samej
        # kolejności co `kpir.kolumny.KOLUMNY`).
        mapowanie = (
            str(wiersz.lp),
            wiersz.data_zdarzenia,
            _pusty_gdy_none(wiersz.kol3_nr_ksef),
            _pusty_gdy_none(wiersz.kol4_nr_dowodu),
            _pusty_gdy_none(wiersz.kol5_id_podatkowy_kraj),
            _pusty_gdy_none(wiersz.kol6_nazwa),
            _pusty_gdy_none(wiersz.kol7_adres),
            wiersz.kol8_opis,
            formatuj_kwote(wiersz.kol9_wartosc_sprzedanych_towarow),
            formatuj_kwote(wiersz.kol10_pozostale_przychody),
            formatuj_kwote(wiersz.kol11_razem_przychod),
            formatuj_kwote(wiersz.kol12_zakup_towarow),
            formatuj_kwote(wiersz.kol13_koszty_uboczne_zakupu),
            formatuj_kwote(wiersz.kol14_wynagrodzenia),
            formatuj_kwote(wiersz.kol15_pozostale_wydatki),
            formatuj_kwote(wiersz.kol16_razem_wydatki),
            "",  # kol.17 wolna
            formatuj_kwote(wiersz.kol18_koszty_br),
            _pusty_gdy_none(wiersz.kol19_uwagi),
            formatuj_kwote(wiersz.przychod_narastajaco),
            formatuj_kwote(wiersz.koszty_narastajaco),
        )
        return mapowanie[kolumna]

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        wiersz = self._wiersze[index.row()]

        if rola in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._wartosc_komorki(wiersz, index.column())

        if rola == Qt.ItemDataRole.BackgroundRole and wiersz.zamkniety:
            # Zamknięty miesiąc rysuje się odmiennie —
            # WYŁĄCZNIE inny kolor tła, bez żadnego aktywnego elementu.
            return _KOLOR_ZAMKNIETY_TLO

        if rola == Qt.ItemDataRole.ToolTipRole and wiersz.zamkniety:
            return f"Miesiąc {wiersz.miesiac} jest zamknięty — wpis tylko do odczytu."

        if index.column() in _INDEKSY_KWOT:
            # Kwoty wyrównane do prawej, cyframi o stałej szerokości
            # (raport wizualny, wada 1, pkt 3).
            if rola == Qt.ItemDataRole.TextAlignmentRole:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            if rola == Qt.ItemDataRole.FontRole:
                return _czcionka_kwot()

        return None
