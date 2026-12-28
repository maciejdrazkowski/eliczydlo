"""`QAbstractTableModel` dla listy faktur sprzedaży.
TYLKO DO ODCZYTU — wystawianie i wysyłka to osobne,
nazwane polecenia z kreatora, nie edycja komórki (ten sam
wzorzec co `gui.model_ksiegi.ModelKsiegi`).

Dane wejściowe (`faktury.widok.WierszFaktury`) niosą już gotowy `Decimal`
i gotowy `status_opis` — ten model formatuje kwotę WYŁĄCZNIE przez
`core.kwoty.formatuj_kwote` (domena) i pokazuje `status_opis` tak, jak
dostał."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.faktury.widok import STATUSY_BEZ_KSIEGOWANIA, WierszFaktury
from eliczydlo.gui import styl

_NAGLOWKI: tuple[str, ...] = (
    "Numer",
    "Data wystawienia",
    "Kontrahent",
    "NIP",
    "Brutto",
    "Status",
    "Nr KSeF",
    "Księgi",
)

#: Status 'robocza' ("przerwana — do dokończenia") rysuje się inaczej —
#: wymaga uwagi użytkownika, w duchu "zamknięty miesiąc rysuje się
#: odmiennie" (ten sam wzorzec sygnalizowania stanu
#: kolorem tła, zastosowany do innego stanu).
_KOLOR_PRZERWANA_TLO = QColor(styl.OSTRZEZENIE_TLO)

#: Faktura wysłana bez kompletu wpisów w księgach — ten sam sposób
#: sygnalizowania co wyżej, mocniejszy kolor, bo to stan gorszy:
#: dokument jest już w rejestrze krajowym, a księga o nim nie wie.
_KOLOR_BRAK_W_KSIEGACH_TLO = QColor(styl.BLAD_TLO)

_INDEKS_BRUTTO = 4
_INDEKS_STATUS = 5


def _z_waluta(kwota: str, waluta: str) -> str:
    """Kwota (już sformatowana przez `formatuj_kwote`) z kodem waluty, gdy faktura nie jest w złotych:
    20 000,00 EUR nie może wyglądać jak 20 000,00 zł."""
    return kwota if waluta == "PLN" else f"{kwota} {waluta}"


class ModelFaktur(QAbstractTableModel):
    def __init__(self, wiersze: tuple[WierszFaktury, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple[WierszFaktury, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def wiersz(self, indeks: int) -> WierszFaktury:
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

    def _wartosc_komorki(self, wiersz: WierszFaktury, kolumna: int) -> str:
        mapowanie = (
            wiersz.numer,
            wiersz.data_wystawienia or "",
            wiersz.nabywca_nazwa or "",
            wiersz.nabywca_nip or "",
            _z_waluta(formatuj_kwote(wiersz.brutto), wiersz.waluta) if wiersz.brutto is not None else "",
            wiersz.status_opis,
            wiersz.nr_ksef or "",
            f"BRAK: {wiersz.braki_ksiegowania}"
            if wiersz.braki_ksiegowania
            else "—" if wiersz.status in STATUSY_BEZ_KSIEGOWANIA else "komplet",
        )
        return mapowanie[kolumna]

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        wiersz = self._wiersze[index.row()]

        if rola in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._wartosc_komorki(wiersz, index.column())

        if rola == Qt.ItemDataRole.BackgroundRole:
            if wiersz.braki_ksiegowania:
                return _KOLOR_BRAK_W_KSIEGACH_TLO
            if wiersz.status == "robocza":
                return _KOLOR_PRZERWANA_TLO

        if rola == Qt.ItemDataRole.TextAlignmentRole and index.column() == _INDEKS_BRUTTO:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

        return None
