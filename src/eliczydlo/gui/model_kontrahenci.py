"""`QAbstractTableModel` dla ekranu Kontrahenci.
TYLKO DO ODCZYTU — sprawdzenie NIP jest osobnym,
nazwanym poleceniem paska narzędzi, nie edycją komórki.

Zasada: kontrahent zweryfikowany dawno to nie kontrahent zweryfikowany.
Interfejs ma to pokazywać, a nie ukrywać za zieloną ikoną — kolumna "Data weryfikacji"
pokazuje więc zawsze DWIE rzeczy naraz: samą datę I liczbę dni, jakie od
niej minęły, plus kolor ostrzegawczy dla wpisów starszych niż
`_PROG_PRZESTARZALY_DNI`.

To NIE jest reguła księgowa ani prawna (jak stopy 20./25. dnia miesiąca w
`terminarz`, czy stop 9a) — biała lista jest wiążąca na dzień KAŻDEJ
transakcji z osobna, więc żaden ustawowy termin ważności zapisu w cache
nie istnieje: nawet wpis sprzed roku był prawdziwy na dzień sprawdzenia.
Próg poniżej to wyłącznie prezentacyjna, umowna wskazówka UI ("czas
przypomnieć sobie, żeby sprawdzić ponownie przed kolejną fakturą do tego
kontrahenta"), analogiczna do zwykłej arytmetyki dat, którą GUI już
wykonuje gdzie indziej (np. `kreator_faktury` liczy domyślne daty z
`date.today`) — nie do arytmetyki KWOT, której GUI ma zakazane (test
architektury, reguła 3: brak `decimal`, nie brak `datetime`)."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor

from eliczydlo.gui import styl
from eliczydlo.kontrahenci.cache import KontrahentLista

_NAGLOWKI: tuple[str, ...] = ("NIP", "Nazwa", "Adres", "Status VAT", "Data weryfikacji")

#: Próg prezentacyjny "zweryfikowany dawno" — patrz docstring modułu.
_PROG_PRZESTARZALY_DNI = 30

_KOLOR_PRZESTARZALY_TLO = QColor(styl.OSTRZEZENIE_TLO)

_INDEKS_DATA = 4


def _dni_temu(data_zapisu: str, dzisiaj: date) -> int | None:
    try:
        return (dzisiaj - date.fromisoformat(data_zapisu)).days
    except ValueError:
        return None


class ModelKontrahenci(QAbstractTableModel):
    def __init__(self, wiersze: tuple[KontrahentLista, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple[KontrahentLista, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def wiersz(self, indeks: int) -> KontrahentLista:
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

    def _dni_temu_wiersza(self, wiersz: KontrahentLista) -> int | None:
        if wiersz.data_statusu is None:
            return None
        return _dni_temu(wiersz.data_statusu, date.today())

    def _przestarzaly(self, wiersz: KontrahentLista) -> bool:
        """Wpis do przeglądu: dawno sprawdzony, albo status bez daty sprawdzenia (sprzed historii)."""
        if wiersz.data_statusu is None:
            return wiersz.status_vat is not None
        dni = self._dni_temu_wiersza(wiersz)
        return dni is not None and dni > _PROG_PRZESTARZALY_DNI

    def _tekst_daty(self, wiersz: KontrahentLista) -> str:
        # Data to dzień sprawdzenia statusu w wykazie, nie data ręcznej edycji karty: bez sprawdzenia nie ma czego pokazać.
        if wiersz.data_statusu is None:
            return ("nie sprawdzano" if wiersz.status_vat is None else "data nieznana")
        dni = self._dni_temu_wiersza(wiersz)
        if dni is None:
            return wiersz.data_statusu
        if dni <= 0:
            return f"{wiersz.data_statusu} (dziś)"
        return f"{wiersz.data_statusu} ({dni} dni temu)"

    def _wartosc_komorki(self, wiersz: KontrahentLista, kolumna: int) -> str:
        mapowanie = (
            wiersz.nip,
            wiersz.nazwa or "",
            wiersz.adres or "",
            wiersz.status_vat or "(nieznany)",
            self._tekst_daty(wiersz),
        )
        return mapowanie[kolumna]

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        wiersz = self._wiersze[index.row()]

        if rola in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._wartosc_komorki(wiersz, index.column())

        if rola == Qt.ItemDataRole.BackgroundRole and index.column() == _INDEKS_DATA:
            if self._przestarzaly(wiersz):
                return _KOLOR_PRZESTARZALY_TLO

        if rola == Qt.ItemDataRole.ToolTipRole and index.column() == _INDEKS_DATA:
            if wiersz.data_statusu is None and wiersz.status_vat is not None:
                return (
                    "Nie wiadomo, kiedy sprawdzono status — wpis sprzed historii sprawdzeń. "
                    "Sprawdź ponownie przed wystawieniem kolejnej faktury do tego kontrahenta."
                )
            if self._przestarzaly(wiersz):
                return (
                    "Zweryfikowany dawno — biała lista jest wiążąca na dzień "
                    "TRANSAKCJI, nie na dzień tego zapisu. Sprawdź ponownie "
                    "przed wystawieniem kolejnej faktury do tego kontrahenta."
                )

        return None
