"""Pole daty, które startuje PUSTE — reguła twarda 5 po stronie okna.

`QDateEdit` zawsze ma jakąś datę; stanu „nie wybrano" w nim nie ma. Dopóki
pole terminu płatności startowało dzisiejszą datą, OKNO wysyłało do warstwy
usług datę, której właściciel nigdy nie podał: wiersz poleceń odmawiał
(`--termin` wymagany, `__main__.py`), a okno po cichu podstawiało dzisiaj.
To jest dokładnie ten defekt, przed którym stoi reguła 5 — z tą różnicą, że
wypełniacz podstawiała POWŁOKA, więc żaden test warstwy usług nie miał jak
go zobaczyć: usługa dostawała poprawną datę i nie miała czego odmówić.

Termin płatności nie jest faktem wynikającym z faktury. Wyznacza datę
wymagalności rozrachunku z odbiorcą (`ksiegi.rozrachunki`) — „14 dni" to
zwyczaj, nie przepis, a dzisiejsza data znaczyłaby „płatne natychmiast".

Rozwiązanie jest wbudowane w Qt i nie wymaga własnego widgetu z checkboxem:
`setSpecialValueText` zamienia JEDNĄ wartość — minimum — na napis. Minimum
ustawione na `_PUSTA` i start właśnie na niej dają pole, które pokazuje
„— wybierz datę —", a `wartosc` zwraca wtedy `None`. Każda data, którą
właściciel naprawdę wybierze, jest większa od minimum, więc `None` znaczy
DOKŁADNIE „nikt nie wybrał", a nie „wybrał coś, czego nie umiem odczytać".
"""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, QEvent, QObject
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QAbstractSpinBox, QCalendarWidget, QDateEdit, QWidget

#: Wartość-znacznik „puste". Data z przeszłości, której żaden dokument
#: tego programu nie użyje, a jednocześnie na tyle późna, że kalendarz
#: Qt otwiera się bez ostrzeżeń. Nie jest nigdy zwracana na zewnątrz —
#: `wartosc` zamienia ją na `None`.
_PUSTA = QDate(1900, 1, 1)

_NAPIS_PUSTY = "— wybierz datę —"


class PoleDatyBezWartosciPoczatkowej(QDateEdit):
    """`QDateEdit` bez daty startowej: dopóki właściciel nie wybierze,
    `wartosc` zwraca `None`, a pole pokazuje `— wybierz datę —`.

    Podklasa, a nie funkcja fabrykująca, bo wołający musi mieć TYPOWANY
    `wartosc`; `QDateEdit.date.toPython` jest w stubach PySide6
    zwykłym `object` i przy każdym użyciu wymagałby zawężania."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCalendarPopup(True)
        self.setMinimumDate(_PUSTA)
        self.setSpecialValueText(_NAPIS_PUSTY)
        self.setDate(_PUSTA)
        kalendarz = self.calendarWidget()
        assert kalendarz is not None  # Qt tworzy kalendarz razem z setCalendarPopup(True)
        kalendarz.installEventFilter(self)

    def wybrano(self) -> bool:
        return self.date() != _PUSTA

    def wyczysc_wybor(self) -> None:
        """Cofa wybór do stanu „— wybierz datę —”, tak jak po utworzeniu pola."""
        self.setDate(_PUSTA)

    def eventFilter(self, obiekt: QObject, zdarzenie: QEvent) -> bool:
        # Qt ustawia stronę kalendarza na wybranej dacie, czyli na 1900 roku dla pustego pola.
        # Pusty kalendarz otwiera się więc na bieżącym miesiącu; data w polu zostaje bez zmian.
        if zdarzenie.type() == QEvent.Type.Show and isinstance(obiekt, QCalendarWidget) and not self.wybrano():
            dzis = QDate.currentDate()
            obiekt.setCurrentPage(dzis.year(), dzis.month())
        return super().eventFilter(obiekt, zdarzenie)

    # Puste pole nie ma kroku. Z „— wybierz datę —” krok dawał 02.01.1900,
    # a ta data od razu wyglądała jak wybór właściciela, którego nie było.
    # Trzy wejścia, bo strzałki, klawisze i kółko idą różnymi drogami Qt.
    def stepBy(self, steps: int) -> None:
        if self.wybrano():
            super().stepBy(steps)

    def stepEnabled(self) -> QAbstractSpinBox.StepEnabledFlag:
        if not self.wybrano():
            return QAbstractSpinBox.StepEnabledFlag.StepNone
        return super().stepEnabled()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.wybrano():
            super().wheelEvent(event)
        else:
            event.ignore()

    def wartosc(self) -> date | None:
        """Wybrana data albo `None`. `None` nie jest tu błędem — jest
        odpowiedzią „nie wybrano", którą wołający ma przekazać dalej
        (odmawia warstwa usług, nie to pole; reguła 5)."""
        if not self.wybrano():
            return None
        wynik = self.date().toPython()
        # To samo zawężenie, co `kreator_faktury._data_z_pola`: stuby
        # PySide6 typują `toPython` jako `object`, bo ta jedna
        # sygnatura obsługuje QDate, QDateTime i QTime naraz.
        assert isinstance(wynik, date)
        return wynik
