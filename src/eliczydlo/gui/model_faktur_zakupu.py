"""`QAbstractTableModel` dla listy faktur zakupu.
TYLKO DO ODCZYTU — zaksięgowanie i pull to osobne,
nazwane polecenia z paska narzędzi ekranu, nie edycja komórki (ten sam wzorzec co
`gui.model_faktur.ModelFaktur` i
`gui.model_ksiegi.ModelKsiegi`).

Dane wejściowe (`ksef.widok.WierszFakturyZakupu`) niosą już gotowy
`Decimal` i gotowy `status_opis` — ten model formatuje kwotę WYŁĄCZNIE
przez `core.kwoty.formatuj_kwote` (domena) i pokazuje `status_opis` tak,
jak dostał (gui/** nie interpretuje statusu ani nie
liczy)."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QColor

from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import styl
from eliczydlo.ksef.widok import WierszFakturyZakupu

_NAGLOWKI: tuple[str, ...] = (
    "Nr KSeF",
    "Nr faktury dostawcy",
    "Sprzedawca",
    "NIP sprzedawcy",
    "Data wystawienia",
    "Netto",
    "VAT",
    "Brutto",
    "Status",
)

#: Kwarantanna (błąd walidacji XSD) rysuje się inaczej — wymaga uwagi
#: użytkownika, ten sam wzorzec sygnalizowania stanu kolorem tła co
#: "przerwana" w `ModelFaktur` i "zamknięty miesiąc" w `ModelKsiegi`.
_KOLOR_KWARANTANNA_TLO = QColor(styl.BLAD_TLO)
#: Już zaksięgowana — stan spokojny, wyróżniony delikatnie na zielono,
#: żeby było widać na pierwszy rzut oka, co jeszcze czeka na księgowanie.
_KOLOR_ZAKSIEGOWANA_TLO = QColor(styl.SUKCES_TLO)

_INDEKS_NETTO = 5
_INDEKS_VAT = 6
_INDEKS_BRUTTO = 7
_INDEKSY_KWOT = frozenset({_INDEKS_NETTO, _INDEKS_VAT, _INDEKS_BRUTTO})


def _z_waluta(kwota: str, waluta: str) -> str:
    """Kwota (już sformatowana przez `formatuj_kwote`) z kodem waluty, gdy faktura nie jest
    w złotych: 1000,00 USD nie może wyglądać jak 1000,00 zł."""
    return kwota if waluta == "PLN" else f"{kwota} {waluta}"


class ModelFakturZakupu(QAbstractTableModel):
    def __init__(self, wiersze: tuple[WierszFakturyZakupu, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self._wiersze = wiersze

    def ustaw_wiersze(self, wiersze: tuple[WierszFakturyZakupu, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def wiersz(self, indeks: int) -> WierszFakturyZakupu:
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

    def _wartosc_komorki(self, wiersz: WierszFakturyZakupu, kolumna: int) -> str:
        mapowanie = (
            wiersz.nr_ksef,
            wiersz.numer_faktury,
            wiersz.sprzedawca_nazwa or "",
            wiersz.sprzedawca_nip or "",
            wiersz.data_wystawienia,
            _z_waluta(formatuj_kwote(wiersz.netto), wiersz.waluta),
            _z_waluta(formatuj_kwote(wiersz.vat), wiersz.waluta),
            _z_waluta(formatuj_kwote(wiersz.brutto), wiersz.waluta),
            wiersz.status_opis,
        )
        return mapowanie[kolumna]

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid():
            return None
        wiersz = self._wiersze[index.row()]

        if rola in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return self._wartosc_komorki(wiersz, index.column())

        if rola == Qt.ItemDataRole.BackgroundRole:
            if wiersz.status_walidacji_xsd == "blad":
                return _KOLOR_KWARANTANNA_TLO
            if wiersz.status_ksiegowania == "zaksiegowana":
                return _KOLOR_ZAKSIEGOWANA_TLO

        if rola == Qt.ItemDataRole.TextAlignmentRole and index.column() in _INDEKSY_KWOT:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

        return None
