"""Zapłata za fakturę na metodzie kasowej (art. 21 ust. 1 i art. 86 ust. 10e ustawy o VAT).

Dialog zbiera dzień zapłaty i kwotę brutto. Pola nie mają wartości domyślnych: dzień i kwotę
program nie zgaduje. Odmowę (zły zapis kwoty, nadpłata, zakup bez wiersza kasowego) daje usługa
`uslugi.vat_kasowy` po zatwierdzeniu, a nie dialog."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej


class ZaplataKasowaDialog(QDialog):
    """Dzień i kwota brutto zapłaty za jedną fakturę na metodzie kasowej. Oba pola startują
    PUSTE; zatwierdzenie bez dnia zostaje w dialogu z komunikatem."""

    def __init__(self, tytul: str, numer: str, opis: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{tytul}: {numer}")
        uklad = QVBoxLayout(self)
        etykieta = QLabel(opis)
        etykieta.setWordWrap(True)
        uklad.addWidget(etykieta)

        self._data = PoleDatyBezWartosciPoczatkowej(self)
        self._kwota = QLineEdit(self)
        self._kwota.setPlaceholderText("np. 4000,00")
        formularz = QFormLayout()
        formularz.addRow("Dzień zapłaty:", self._data)
        formularz.addRow("Kwota brutto w zł:", self._kwota)
        uklad.addLayout(formularz)

        self._przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zapisz zapłatę")
        self._przyciski.accepted.connect(self._zatwierdz)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)

    def _zatwierdz(self) -> None:
        if self._data.wartosc() is None:
            QMessageBox.warning(self, "Zapłata na metodzie kasowej", "Podaj dzień zapłaty.")
            return
        self.accept()

    def zaplata(self) -> tuple[date | None, str]:
        return self._data.wartosc(), self._kwota.text().strip()
