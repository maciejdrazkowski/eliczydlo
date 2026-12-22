"""Dialogi kartoteki ubezpieczeń wspólne dla ekranów, które zapisują podstawę z etatu.

`PodstawaEtatuDialog` zbiera tekst pól „Podstawa z etatu” dla jednej osoby: miesiące od–do
i kwotę za miesiąc. Ten sam dialog otwiera ekran „Profile ubezpieczeniowe” (tor KPiR) i ekran
„Osoby i umowy” (kartoteka płacowa, obie formy prawne). Dialog niczego nie waliduje poza
obecnością pól; usługa `uslugi.podatki.zapisz_podstawe_etatu` odmawia resztą, tą samą drogą co CLI.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)


class PodstawaEtatuDialog(QDialog):
    """„+ Podstawa z etatu": podstawa emerytalna i rentowa z etatu za miesiące
    od–do (albo bez końca). Zmiana od miesiąca zamyka poprzednie otwarte okno
    miesiąc wcześniej; to robi usługa, dialog tylko zbiera tekst."""

    def __init__(self, opis_osoby: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Podstawa z etatu: {opis_osoby}")

        self._miesiac_od = QLineEdit()
        self._miesiac_od.setPlaceholderText("RRRR-MM, np. 2027-01")
        self._miesiac_do = QLineEdit()
        self._miesiac_do.setPlaceholderText("RRRR-MM, ostatni miesiąc włącznie")
        self._miesiac_do.setEnabled(False)
        # Domyślnie okno trwa: przypadkowy Ok nie zamknie go na jakimś miesiącu.
        self._trwa = QCheckBox("Okno trwa (bez końca)")
        self._trwa.setChecked(True)
        self._trwa.toggled.connect(lambda zaznaczony: self._miesiac_do.setEnabled(not zaznaczony))
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("np. 4950,00; rzeczywista podstawa z etatu za miesiąc; poniżej minimalnego wynagrodzenia program odmawia")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Miesiąc od:", self._miesiac_od)
        uklad_formularza.addRow("Miesiąc do:", self._miesiac_do)
        uklad_formularza.addRow("", self._trwa)
        uklad_formularza.addRow("Kwota za miesiąc (zł):", self._kwota)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._miesiac_od.text().strip() or not self._kwota.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc początku i kwotę.")
            return
        if self._trwa.isChecked() and self._miesiac_do.text().strip():
            QMessageBox.warning(
                self,
                "Sprzeczne dane",
                "Wpisano miesiąc końca, a zaznaczono „Okno trwa (bez końca)”. Odznacz jedno z dwóch.",
            )
            return
        if not self._trwa.isChecked() and not self._miesiac_do.text().strip():
            QMessageBox.warning(
                self,
                "Brak danych",
                "Podaj miesiąc końca albo zaznacz „Okno trwa (bez końca)”.",
            )
            return
        self.accept()

    def miesiac_od(self) -> str:
        return self._miesiac_od.text().strip()

    def miesiac_do(self) -> str | None:
        return None if self._trwa.isChecked() else self._miesiac_do.text().strip()

    def kwota(self) -> str:
        return self._kwota.text().strip()
