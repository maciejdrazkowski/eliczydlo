"""`QAbstractTableModel` dla ekranu Środki trwałe.
TYLKO DO ODCZYTU — przyjęcie środka i zaksięgowanie
odpisu są osobnymi, nazwanymi poleceniami paska narzędzi, nie edycją
komórki.

Zasada: ewidencja środków trwałych nie wchodzi do remanentu. To dwie
różne rzeczy i interfejs ich nie zaciera — ten ekran (i ten model)
pokazuje WYŁĄCZNIE dane z
`kpir.srodki_trwale.wszystkie_srodki_trwale`, nigdy nic z remanentu; nie
ma tu żadnego przełącznika ani wspólnej tabeli z pozycjami remanentowymi.

Dane wejściowe (`kpir.srodki_trwale.WierszSrodkaTrwalego`) niosą już
gotowy `Decimal` dla wartości i odpisów — ten model formatuje je
WYŁĄCZNIE przez `core.kwoty.formatuj_kwote` (domena), nigdy nie liczy
netto ani odpisu samo."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt

from eliczydlo.core.kwoty import formatuj_kwote, formatuj_procent
from eliczydlo.kpir.srodki_trwale import WierszSrodkaTrwalego

_NAGLOWKI: tuple[str, ...] = (
    "Nazwa",
    "KŚT",
    "Data przyjęcia",
    "Wartość początkowa",
    "Metoda",
    "Stawka roczna",
    "Odpis miesięczny",
    "Dotychczasowe odpisy",
    "Wartość netto",
    "Zbycie",
)

_INDEKSY_KWOT = frozenset({3, 6, 7, 8})
_INDEKS_STAWKA = 5
_INDEKS_NETTO = 8


def _podpowiedz_netto(wiersz: WierszSrodkaTrwalego) -> str:
    """Wyjaśnia różnicę między wartością początkową a netto: umorzenie sprzed ksiąg i odpisy z programu.
    Podpowiedź zawsze podaje trzy kwoty, nawet gdy umorzenie sprzed ksiąg wynosi zero."""
    return (
        f"Wartość początkowa {formatuj_kwote(wiersz.wartosc_poczatkowa)} zł, "
        f"umorzenie sprzed ksiąg {formatuj_kwote(wiersz.umorzenie_sprzed_ksiag)} zł, "
        f"odpisy z programu {formatuj_kwote(wiersz.dotychczasowe_odpisy)} zł."
    )


def _zbycie(wiersz: WierszSrodkaTrwalego) -> str:
    """Data zbycia i kod przyczyny (`PRZYCZYNY_ZBYCIA`), a pusta komórka dla składnika czynnego."""
    if wiersz.data_zbycia is None:
        return ""
    if wiersz.przyczyna_zbycia is None:
        return wiersz.data_zbycia
    return f"{wiersz.data_zbycia} ({wiersz.przyczyna_zbycia})"


class ModelSrodkiTrwale(QAbstractTableModel):
    def __init__(self, wiersze: tuple[WierszSrodkaTrwalego, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple[WierszSrodkaTrwalego, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def wiersz(self, indeks: int) -> WierszSrodkaTrwalego:
        return self._wiersze[indeks]

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self._wiersze)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(_NAGLOWKI)

    def headerData(self, sekcja, orientacja, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientacja != Qt.Orientation.Horizontal:
            return None
        if rola == Qt.ItemDataRole.DisplayRole:
            return _NAGLOWKI[sekcja]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex):  # noqa: N802
        # CELOWO bez Qt.ItemIsEditable — patrz docstring modułu.
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def _wartosc_komorki(self, wiersz: WierszSrodkaTrwalego, kolumna: int) -> str:
        mapowanie = (
            wiersz.nazwa,
            wiersz.kst,
            wiersz.data_przyjecia,
            formatuj_kwote(wiersz.wartosc_poczatkowa),
            wiersz.metoda_amortyzacji,
            # `formatuj_procent` (domena, `core.kwoty`) — nie mnożenie
            # przez 100 w tym module.
            formatuj_procent(wiersz.stawka_amortyzacji_roczna),
            formatuj_kwote(wiersz.odpis_miesieczny),
            formatuj_kwote(wiersz.dotychczasowe_odpisy),
            formatuj_kwote(wiersz.wartosc_netto),
            _zbycie(wiersz),
        )
        return mapowanie[kolumna]

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        wiersz = self._wiersze[index.row()]

        if rola in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._wartosc_komorki(wiersz, index.column())

        if rola == Qt.ItemDataRole.TextAlignmentRole and (
            index.column() in _INDEKSY_KWOT or index.column() == _INDEKS_STAWKA
        ):
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

        if rola == Qt.ItemDataRole.ToolTipRole and index.column() == _INDEKS_NETTO:
            return _podpowiedz_netto(wiersz)

        return None
