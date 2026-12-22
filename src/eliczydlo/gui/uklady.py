"""Układ, który mieści się w wąskim oknie: zawijane rzędy, zawijane pola wyboru i przewijanie całego ekranu.

`QStackedWidget` w oknie głównym bierze minimalny rozmiar z największego ekranu. Jeden rząd dwudziestu przycisków albo
jedno długie zdanie bez zawijania na jednym ekranie rozpychało całe okno do 7942 px. Pilnuje tego
`tests/test_gui_rozmiar_okna.py`."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QPaintEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QLayout,
    QLayoutItem,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from eliczydlo.gui import styl

#: Szerokość napisu pola wyboru, poniżej której zawijanie jest nieczytelne. Pole nie żąda więcej miejsca niż tyle.
_MINIMALNA_SZEROKOSC_NAPISU = 240
#: Szerokość napisu, na którą pole żąda miejsca w `sizeHint`. Od niej zależy domyślna szerokość dialogu, więc dłuższe
#: zdanie zawija się w tej szerokości zamiast rozpychać dialog do długości całego zdania.
_DOMYSLNA_SZEROKOSC_NAPISU = 420


class RzadZawijany(QLayout):
    """Rząd, który przenosi elementy do następnej linii, gdy nie mieszczą się na szerokość.

    Zastępuje `QHBoxLayout` w pasku przycisków i pól: ma `addWidget`, `addLayout`, `addStretch` i `addSpacing`. Elementy
    dostają swój `sizeHint`, więc rozciągliwość i odstępy elastyczne nie mają tu znaczenia i są pomijane."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__()
        self._elementy: list[QLayoutItem] = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(styl.ODSTEP_S)
        if parent is not None:
            parent.setLayout(self)

    # --- to, co wołają ekrany (nazwy z `QBoxLayout`) ---

    def addWidget(self, w: QWidget, rozciagliwosc: int = 0, wyrownanie: object = None) -> None:  # noqa: N802
        del rozciagliwosc, wyrownanie
        self.addChildWidget(w)
        self.addItem(QWidgetItem(w))

    def addLayout(self, uklad: QLayout, rozciagliwosc: int = 0) -> None:  # noqa: N802
        del rozciagliwosc
        self.addChildLayout(uklad)
        self.addItem(uklad)

    def addStretch(self, rozciagliwosc: int = 0) -> None:  # noqa: N802
        del rozciagliwosc

    def addSpacing(self, odstep: int) -> None:  # noqa: N802
        del odstep

    # --- umowa `QLayout` ---

    def addItem(self, element: QLayoutItem) -> None:  # noqa: N802
        self._elementy.append(element)
        self.invalidate()

    def count(self) -> int:
        return len(self._elementy)

    def itemAt(self, indeks: int) -> QLayoutItem | None:  # noqa: N802
        return self._elementy[indeks] if 0 <= indeks < len(self._elementy) else None

    def takeAt(self, indeks: int) -> QLayoutItem | None:  # noqa: N802
        return self._elementy.pop(indeks) if 0 <= indeks < len(self._elementy) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, szerokosc: int) -> int:  # noqa: N802
        return self._rozloz(QRect(0, 0, szerokosc, 0), ustaw=False)

    def setGeometry(self, prostokat: QRect) -> None:  # noqa: N802
        super().setGeometry(prostokat)
        self._rozloz(prostokat, ustaw=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        rozmiar = QSize()
        for element in self._elementy:
            if not element.isEmpty():
                rozmiar = rozmiar.expandedTo(element.minimumSize())
        marginesy = self.contentsMargins()
        return rozmiar + QSize(marginesy.left() + marginesy.right(), marginesy.top() + marginesy.bottom())

    def _rozloz(self, prostokat: QRect, *, ustaw: bool) -> int:
        """Rozkłada elementy liniami i zwraca potrzebną wysokość razem z marginesami."""
        marginesy = self.contentsMargins()
        obszar = prostokat.adjusted(marginesy.left(), marginesy.top(), -marginesy.right(), -marginesy.bottom())
        odstep = max(self.spacing(), 0)
        x, y, wysokosc_linii = obszar.x(), obszar.y(), 0
        for element in self._elementy:
            if element.isEmpty():
                continue
            szerokosc = max(min(element.sizeHint().width(), obszar.width()), element.minimumSize().width())
            wysokosc = element.sizeHint().height()
            if element.hasHeightForWidth():
                wysokosc = element.heightForWidth(szerokosc)
            if x > obszar.x() and x + szerokosc > obszar.x() + obszar.width():
                x, y, wysokosc_linii = obszar.x(), y + wysokosc_linii + odstep, 0
            if ustaw:
                element.setGeometry(QRect(QPoint(x, y), QSize(szerokosc, wysokosc)))
            x += szerokosc + odstep
            wysokosc_linii = max(wysokosc_linii, wysokosc)
        return y + wysokosc_linii - prostokat.y() + marginesy.bottom()


class PoleWyboruZawijane(QCheckBox):
    """`QCheckBox` z zawijanym napisem. Zwykłe pole wyboru trzyma cały napis w jednej linii i żąda jej szerokości.

    Znacznik rysuje styl (z arkuszem), a napis obok niego ta klasa. Kliknięcie w napis działa jak w zwykłym polu."""

    def __init__(self, tekst: str = "", parent: QWidget | None = None) -> None:
        super().__init__(tekst, parent)
        polityka = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        polityka.setHeightForWidth(True)
        self.setSizePolicy(polityka)

    def _wysokosc_wiersza(self) -> int:
        return super().sizeHint().height()

    def _wciecie(self) -> int:
        """Miejsce na znacznik i odstęp za nim, z arkusza stylów."""
        opcja = QStyleOptionButton()
        self.initStyleOption(opcja)
        opcja.rect = QRect(0, 0, 1000, self._wysokosc_wiersza())
        return self.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, opcja, self).left()

    def _flagi(self) -> int:
        return int(Qt.AlignmentFlag.AlignLeft.value | Qt.AlignmentFlag.AlignTop.value) | int(
            Qt.TextFlag.TextWordWrap.value | Qt.TextFlag.TextShowMnemonic.value
        )

    def _wysokosc_napisu(self, szerokosc: int) -> int:
        return self.fontMetrics().boundingRect(QRect(0, 0, max(szerokosc, 1), 100000), self._flagi(), self.text()).height()

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, szerokosc: int) -> int:  # noqa: N802
        wiersz = self._wysokosc_wiersza()
        nadmiar = max(wiersz - self.fontMetrics().height(), 0)
        return max(wiersz, self._wysokosc_napisu(szerokosc - self._wciecie()) + nadmiar)

    def sizeHint(self) -> QSize:  # noqa: N802
        szerokosc = min(super().sizeHint().width(), self._wciecie() + _DOMYSLNA_SZEROKOSC_NAPISU)
        return QSize(szerokosc, self.heightForWidth(szerokosc))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        pelny = super().sizeHint()
        return QSize(min(pelny.width(), self._wciecie() + _MINIMALNA_SZEROKOSC_NAPISU), pelny.height())

    def paintEvent(self, zdarzenie: QPaintEvent) -> None:  # noqa: N802
        del zdarzenie
        malarz = QStylePainter(self)
        opcja = QStyleOptionButton()
        self.initStyleOption(opcja)
        wiersz = self._wysokosc_wiersza()
        opcja.rect = QRect(0, 0, self.width(), wiersz)
        opcja.text = ""
        malarz.drawControl(QStyle.ControlElement.CE_CheckBox, opcja)
        wciecie = self._wciecie()
        gora = max((wiersz - self.fontMetrics().height()) // 2, 0)
        malarz.drawItemText(
            QRect(wciecie, gora, self.width() - wciecie, self.height() - gora),
            self._flagi(),
            self.palette(),
            self.isEnabled(),
            self.text(),
            self.foregroundRole(),
        )

    def hitButton(self, punkt: QPoint) -> bool:  # noqa: N802
        return self.rect().contains(punkt)


def napis_zawijany(tekst: str = "") -> QLabel:
    """`QLabel` na zdanie objaśnienia: zawija się do szerokości ekranu."""
    etykieta = QLabel(tekst)
    etykieta.setWordWrap(True)
    return etykieta


def uklad_przewijany(ekran: QWidget) -> QVBoxLayout:
    """Pionowy układ treści `ekran`-u w polu przewijania; zastępuje `QVBoxLayout(self)`.

    Ekran wyższy niż okno przewija się w pionie. Treść wypełnia całe okno, gdy jest niższa."""
    przewijanie = QScrollArea()
    przewijanie.setObjectName("ekran_przewijanie")
    przewijanie.setWidgetResizable(True)
    przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
    # `Ignored`: rozmiar treści nie ma ciągnąć za sobą rozmiaru okna.
    przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
    tresc = QWidget()
    przewijanie.setWidget(tresc)
    zewnetrzny = QVBoxLayout(ekran)
    zewnetrzny.setContentsMargins(0, 0, 0, 0)
    zewnetrzny.addWidget(przewijanie)
    return QVBoxLayout(tresc)
