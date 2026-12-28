"""Dialogi kartoteki ubezpieczeń wspólne dla ekranów, które zapisują podstawę z etatu.

`PodstawaEtatuDialog` zbiera tekst pól „Podstawa z etatu” dla jednej osoby: miesiące od–do
i kwotę za miesiąc. `ZamknijPodstaweEtatuDialog` zbiera ostatni miesiąc okna i potwierdzenie korekty DRA.
Te same dialogi otwiera ekran „Profile ubezpieczeniowe” (tor KPiR) i ekran „Osoby i umowy” (kartoteka płacowa,
obie formy prawne). Dialogi niczego nie walidują poza obecnością pól; usługa `uslugi.podatki` odmawia resztą,
tą samą drogą co CLI.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)


#: Jedna treść pola potwierdzenia dla zmian, które mogą przeliczyć rozliczone miesiące (okno profilu i kartoteka płacowa).
TEKST_POTWIERDZENIA_KOREKTY = (
    "Potwierdzam korektę DRA za miesiące już rozliczone (wpłata albo złożona DRA), które ta zmiana przelicza. "
    "Bez zaznaczenia taka zmiana odmawia i nic nie zapisuje."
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
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Miesiąc od:", self._miesiac_od)
        uklad_formularza.addRow("Miesiąc do:", self._miesiac_do)
        uklad_formularza.addRow("", self._trwa)
        uklad_formularza.addRow("Kwota za miesiąc (zł):", self._kwota)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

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

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class ZamknijPodstaweEtatuDialog(QDialog):
    """„Zamknij podstawę z etatu”: ostatni miesiąc okna, włącznie. Program nie zgaduje końca okna."""

    def __init__(self, opis_osoby: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zamknij podstawę z etatu")
        self._miesiac = QLineEdit()
        self._miesiac.setPlaceholderText("RRRR-MM, ostatni miesiąc okna, włącznie")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Osoba:", QLabel(opis_osoby))
        uklad_formularza.addRow("Ostatni miesiąc:", self._miesiac)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._miesiac.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj ostatni miesiąc okna (RRRR-MM).")
            return
        self.accept()

    def miesiac_tekst(self) -> str:
        return self._miesiac.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class PoprawPodstaweEtatuDialog(QDialog):
    """„Popraw podstawę z etatu”: miesiące od–do i kwota za miesiąc okna. Rozliczone miesiące, które przelicza stary
    albo nowy zakres, zmienia tylko potwierdzenie korekty DRA."""

    def __init__(self, opis_okna: str, miesiac_od: str, miesiac_do: str, kwota: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Popraw podstawę z etatu")
        self._miesiac_od = QLineEdit(miesiac_od)
        self._miesiac_od.setPlaceholderText("RRRR-MM")
        self._miesiac_do = QLineEdit(miesiac_do)
        self._miesiac_do.setPlaceholderText("RRRR-MM, ostatni miesiąc włącznie")
        self._trwa = QCheckBox("Okno trwa (bez końca)")
        self._trwa.setChecked(not miesiac_do)
        self._miesiac_do.setEnabled(not self._trwa.isChecked())
        self._trwa.toggled.connect(lambda zaznaczony: self._miesiac_do.setEnabled(not zaznaczony))
        self._kwota = QLineEdit(kwota)
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okno:", QLabel(opis_okna))
        uklad_formularza.addRow("Miesiąc od:", self._miesiac_od)
        uklad_formularza.addRow("Miesiąc do:", self._miesiac_do)
        uklad_formularza.addRow("", self._trwa)
        uklad_formularza.addRow("Kwota za miesiąc (zł):", self._kwota)
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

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
        if not self._trwa.isChecked() and not self._miesiac_do.text().strip():
            QMessageBox.warning(
                self, "Brak danych", "Podaj miesiąc końca albo zaznacz „Okno trwa (bez końca)”."
            )
            return
        self.accept()

    def miesiac_od(self) -> str:
        return self._miesiac_od.text().strip()

    def miesiac_do(self) -> str | None:
        return None if self._trwa.isChecked() else self._miesiac_do.text().strip()

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class UsunPodstaweEtatuDialog(QDialog):
    """„Usuń podstawę z etatu”: okno wpisane przez pomyłkę. Rozliczone miesiące okna zmienia tylko potwierdzenie korekty DRA."""

    def __init__(self, opis_okna: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Usuń podstawę z etatu")
        self._potwierdzenie_korekty = QCheckBox(TEKST_POTWIERDZENIA_KOREKTY)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Okno:", QLabel(opis_okna))
        uklad_formularza.addRow("", self._potwierdzenie_korekty)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def potwierdzam_korekte_dra(self) -> bool:
        return self._potwierdzenie_korekty.isChecked()


class PoprawOsobeDialog(QDialog):
    """„Popraw dane osoby”: literówka w imieniu albo nazwisku. PESEL i okresy zostają."""

    def __init__(self, imie: str, nazwisko: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Popraw imię i nazwisko")
        self._imie = QLineEdit(imie)
        self._nazwisko = QLineEdit(nazwisko)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Imię:", self._imie)
        uklad_formularza.addRow("Nazwisko:", self._nazwisko)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._imie.text().strip() or not self._nazwisko.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj imię i nazwisko.")
            return
        self.accept()

    def imie(self) -> str:
        return self._imie.text().strip()

    def nazwisko(self) -> str:
        return self._nazwisko.text().strip()
