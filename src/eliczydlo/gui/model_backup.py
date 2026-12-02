"""`QAbstractTableModel` dla listy zrzutów lokalnych na ekranie „Centrum
systemu > Backup". TYLKO DO ODCZYTU —
wszystkie akcje (utworzenie kopii, wysyłka, test odtworzenia) są
osobnymi, nazwanymi przyciskami paska narzędzi, nie edycją komórki (ten
sam wzorzec co `model_srodki_trwale.ModelSrodkiTrwale`).

Dane wejściowe (`uslugi.backup.ZrzutLokalny`) niosą już gotowe napisy
(`data_tekst`, `rozmiar_tekst`, `sha256`) — ten model nic nie formatuje
i nic nie liczy."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt

from eliczydlo.uslugi.backup import ZrzutLokalny

_NAGLOWKI: tuple[str, ...] = ("Plik", "Data (UTC)", "Rozmiar", "SHA-256", "Wysłano do")


class ModelZrzutyBackup(QAbstractTableModel):
    def __init__(self, wiersze: tuple[ZrzutLokalny, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple[ZrzutLokalny, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def wiersz(self, indeks: int) -> ZrzutLokalny:
        return self._wiersze[indeks]

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self._wiersze)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(_NAGLOWKI)

    def headerData(self, sekcja, orientacja, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientacja != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return _NAGLOWKI[sekcja]
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex):  # noqa: N802
        # CELOWO bez Qt.ItemIsEditable — patrz docstring modułu.
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def _wartosc_komorki(self, wiersz: ZrzutLokalny, kolumna: int) -> str:
        mapowanie = (
            wiersz.nazwa_pliku,
            wiersz.data_tekst,
            wiersz.rozmiar_tekst,
            wiersz.sha256,
            ", ".join(wiersz.wyslany_do) if wiersz.wyslany_do else "—",
        )
        return mapowanie[kolumna]

    def data(self, index: QModelIndex | QPersistentModelIndex, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        wiersz = self._wiersze[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._wartosc_komorki(wiersz, index.column())
        return None
