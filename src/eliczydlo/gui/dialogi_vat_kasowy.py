"""Zapłata za fakturę na metodzie kasowej (art. 21 ust. 1 i art. 86 ust. 10e ustawy o VAT).

Dialog zbiera dzień zapłaty i kwotę brutto. Pola nie mają wartości domyślnych: dzień i kwotę
program nie zgaduje. Odmowę (zły zapis kwoty, nadpłata, zakup bez wiersza kasowego) daje usługa
`uslugi.vat_kasowy` po zatwierdzeniu, a nie dialog."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli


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


class ListaZaplatKasowychDialog(QDialog):
    """Zapłaty wpisane ręcznie, sprzedaż i zakup. Zaznaczoną można cofnąć: po potwierdzeniu dialog zwraca
    (rodzaj, nr zapłaty), a usługa cofa ją przy zapisie. Zamknięcie bez wyboru nic nie zapisuje."""

    _NAGLOWKI = ("Rodzaj", "Nr zapłaty", "Dzień zapłaty", "Kwota brutto", "Faktura")

    def __init__(self, zaplaty: Sequence[Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zapłaty kasowe wpisane ręcznie")
        self._zaplaty = tuple(zaplaty)
        self._wybrana: tuple[str, int] | None = None
        uklad = QVBoxLayout(self)
        if not self._zaplaty:
            uklad.addWidget(QLabel("Brak zapłat wpisanych ręcznie."))
        self._tabela = QTableWidget(len(self._zaplaty), len(self._NAGLOWKI), self)
        self._tabela.setHorizontalHeaderLabels(list(self._NAGLOWKI))
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for wiersz, z in enumerate(self._zaplaty):
            komorki = (
                {"sprzedaz": "sprzedaż", "zakup": "zakup", "bez_rachunku": "zakup, gotówka"}[z.rodzaj],
                str(z.id),
                z.data_zaplaty,
                f"{z.kwota_brutto} zł",
                z.numer_faktury,
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        uklad.addWidget(self._tabela)

        self._przyciski = QDialogButtonBox()
        self._cofnij = self._przyciski.addButton("Cofnij zaznaczoną", QDialogButtonBox.ButtonRole.AcceptRole)
        self._cofnij.setEnabled(bool(self._zaplaty))
        self._cofnij.clicked.connect(self._cofnij_zaznaczona)
        self._przyciski.addButton(QDialogButtonBox.StandardButton.Close)
        self._przyciski.rejected.connect(self.reject)
        uklad.addWidget(self._przyciski)

    def _cofnij_zaznaczona(self) -> None:
        wiersz = self._tabela.currentRow()
        if wiersz < 0:
            QMessageBox.warning(self, "Cofnięcie zapłaty", "Zaznacz zapłatę, którą chcesz cofnąć.")
            return
        z = self._zaplaty[wiersz]
        odpowiedz = QMessageBox.question(
            self,
            "Cofnięcie zapłaty",
            f"Usunąć zapłatę {z.kwota_brutto} zł z dnia {z.data_zaplaty} za fakturę {z.numer_faktury}? "
            "Zmienia to VAT z tego miesiąca w JPK; ślad zostaje w dzienniku zdarzeń.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._wybrana = (z.rodzaj, z.id)
        self.accept()

    def wybrana(self) -> tuple[str, int] | None:
        return self._wybrana
