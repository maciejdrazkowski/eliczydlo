"""Formularze ekranu „Sprawozdanie finansowe": zatrudnienie w etatach, podpis
i badanie, rodzaj zarządu. Dialogi zbierają napisy i niczego nie sprawdzają
poza pustymi polami; daty, liczby i nazwiska sprawdza usługa
(`klienci.polecenia.zapisz_zatrudnienie` / `zapisz_podpis`), tą samą drogą co
CLI `ksiegi zatrudnienie` i `ksiegi podpis`."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.gui.uklady import napis_zawijany
from eliczydlo.klienci.polecenia import ZARZADY_PODPISU

_PODPOWIEDZ_DATE = "RRRR-MM-DD"

_ETYKIETY_ZARZADU: dict[str, str] = {
    "": "nie wpisano",
    "jednoosobowy": "jednoosobowy",
    "wieloosobowy": "wieloosobowy (wpisz pozostałych członków)",
}


def _przyciski(dialog: QDialog, tekst_zapisu: str) -> QDialogButtonBox:
    przyciski = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
    )
    przyciski.button(QDialogButtonBox.StandardButton.Ok).setText(tekst_zapisu)
    przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
    przyciski.accepted.connect(dialog.accept)
    przyciski.rejected.connect(dialog.reject)
    return przyciski


def _wymagane(dialog: QWidget, pola: dict[str, str]) -> bool:
    puste = [nazwa for nazwa, wartosc in pola.items() if not wartosc.strip()]
    if puste:
        QMessageBox.warning(
            dialog, "Brak danych", "Uzupełnij: " + ", ".join(puste) + "."
        )
        return False
    return True


class ZatrudnienieDialog(QDialog):
    """Oświadczenie kierownika o średniorocznym zatrudnieniu w etatach. Używane,
    gdy kartoteka płac nie ma umów o pracę w okresie (art. 3 ust. 1 pkt 1a lit. c)."""

    def __init__(self, parent: QWidget | None = None, *, zapisane: dict[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zatrudnienie w etatach")
        self._etaty = QLineEdit()
        self._etaty.setObjectName("zatrudnienie_etaty")
        self._oswiadczyl = QLineEdit()
        self._oswiadczyl.setObjectName("zatrudnienie_oswiadczyl")
        self._dzien = QLineEdit()
        self._dzien.setPlaceholderText(_PODPOWIEDZ_DATE)
        self._dzien.setObjectName("zatrudnienie_dzien")

        formularz = QFormLayout()
        formularz.addRow("Średnioroczne zatrudnienie w etatach", self._etaty)
        formularz.addRow("Składa oświadczenie (imię i nazwisko)", self._oswiadczyl)
        formularz.addRow("Data oświadczenia", self._dzien)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Liczone tylko wtedy, gdy kartoteka płac nie ma umów o pracę w okresie. "
                "Zero etatów to wartość, którą trzeba wpisać, nie brak wpisu."
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(_przyciski(self, "Zapisz oświadczenie"))
        if zapisane:
            self._etaty.setText(zapisane["etaty"])
            self._oswiadczyl.setText(zapisane["oswiadczyl"])
            self._dzien.setText(zapisane["dzien"])

    def wartosci(self) -> tuple[str, str, str]:
        return self._etaty.text(), self._oswiadczyl.text(), self._dzien.text()

    def accept(self) -> None:
        if _wymagane(
            self,
            {
                "Średnioroczne zatrudnienie w etatach": self._etaty.text(),
                "Składa oświadczenie": self._oswiadczyl.text(),
                "Data oświadczenia": self._dzien.text(),
            },
        ):
            super().accept()


_KATEGORIE_STATUSU: tuple[tuple[str, str], ...] = (
    ("mikro", "mikro"),
    ("mala", "mała"),
    ("inna", "inna"),
)


class StatusRokuDialog(QDialog):
    """Status jednostki w roku poprzedzającym okres. Potrzebny, gdy księgi nie mają wszystkich lat od początku
    działalności (art. 3 ust. 1 pkt 1a i 1b ustawy o rachunkowości). Bez wartości domyślnej: w liście nic nie jest wybrane."""

    def __init__(self, parent: QWidget | None = None, *, zapisane: dict[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Status roku poprzedniego")
        self._kategoria = QComboBox()
        self._kategoria.setObjectName("status_roku_kategoria")
        self._kategoria.addItem("wybierz z listy", "")
        for kod, etykieta in _KATEGORIE_STATUSU:
            self._kategoria.addItem(etykieta, kod)
        self._osoba = QLineEdit()
        self._osoba.setObjectName("status_roku_osoba")
        self._dzien = QLineEdit()
        self._dzien.setPlaceholderText(_PODPOWIEDZ_DATE)
        self._dzien.setObjectName("status_roku_dzien")

        formularz = QFormLayout()
        formularz.addRow("Status jednostki w roku poprzedzającym", self._kategoria)
        formularz.addRow("Status ustalił (imię i nazwisko)", self._osoba)
        formularz.addRow("Data ustalenia statusu", self._dzien)

        uklad = QVBoxLayout(self)
        uklad.addWidget(
            napis_zawijany(
                "Program nie zgaduje tego statusu. Podaj go, gdy księgi nie mają wszystkich lat od początku "
                "działalności. Zapis zostaje w dzienniku z datą i osobą."
            )
        )
        uklad.addLayout(formularz)
        uklad.addWidget(_przyciski(self, "Zapisz status"))
        if zapisane:
            indeks = self._kategoria.findData(zapisane["kategoria"])
            self._kategoria.setCurrentIndex(max(indeks, 0))
            self._osoba.setText(zapisane["osoba"])
            self._dzien.setText(zapisane["dzien"])

    def wartosci(self) -> tuple[str, str, str]:
        return str(self._kategoria.currentData() or ""), self._osoba.text(), self._dzien.text()

    def accept(self) -> None:
        kategoria, osoba, dzien = self.wartosci()
        if _wymagane(
            self,
            {
                "Status jednostki": kategoria,
                "Status ustalił": osoba,
                "Data ustalenia statusu": dzien,
            },
        ):
            super().accept()


class PodpisDialog(QDialog):
    """Podpis sprawozdania, sprawozdanie z działalności, umowa o badanie i zarząd.

    Zarząd wieloosobowy: pozostali członkowie wpisują się jeden w wierszu, jako
    `Nazwisko: oswiadczenie` albo `Nazwisko: odmowa` (art. 52 ust. 2b)."""

    def __init__(self, parent: QWidget | None = None, *, zapisane: dict[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Podpis sprawozdania i badanie")
        self._podpisal = QLineEdit()
        self._podpisal.setObjectName("podpis_podpisal")
        self._dzien = QLineEdit()
        self._dzien.setPlaceholderText(_PODPOWIEDZ_DATE)
        self._dzien.setObjectName("podpis_dzien")
        self._dzialalnosc_dzien = QLineEdit()
        self._dzialalnosc_dzien.setPlaceholderText(_PODPOWIEDZ_DATE)
        self._dzialalnosc_dzien.setObjectName("podpis_dzialalnosc_dzien")
        self._badanie_firma = QLineEdit()
        self._badanie_firma.setObjectName("podpis_badanie_firma")
        self._badanie_umowa_dzien = QLineEdit()
        self._badanie_umowa_dzien.setPlaceholderText(_PODPOWIEDZ_DATE)
        self._badanie_umowa_dzien.setObjectName("podpis_badanie_umowa_dzien")
        self._zarzad = QComboBox()
        self._zarzad.setObjectName("podpis_zarzad")
        for wartosc in ZARZADY_PODPISU:
            self._zarzad.addItem(_ETYKIETY_ZARZADU[wartosc], wartosc)
        self._czlonkowie = QPlainTextEdit()
        self._czlonkowie.setObjectName("podpis_czlonkowie")
        self._czlonkowie.setPlaceholderText("Nazwisko: oswiadczenie\nNazwisko: odmowa")

        formularz = QFormLayout()
        formularz.addRow("Podpisał (imię i nazwisko)", self._podpisal)
        formularz.addRow("Data podpisu", self._dzien)
        formularz.addRow("Sprawozdanie z działalności sporządzono", self._dzialalnosc_dzien)
        formularz.addRow("Firma audytorska (gdy badanie)", self._badanie_firma)
        formularz.addRow("Data umowy o badanie", self._badanie_umowa_dzien)
        formularz.addRow("Zarząd", self._zarzad)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(QLabel("Pozostali członkowie zarządu wieloosobowego (jeden w wierszu):"))
        uklad.addWidget(self._czlonkowie)
        uklad.addWidget(_przyciski(self, "Zapisz podpis"))
        if zapisane:
            self._podpisal.setText(zapisane["podpisal"])
            self._dzien.setText(zapisane["dzien"])
            self._dzialalnosc_dzien.setText(zapisane["dzialalnosc_dzien"])
            self._badanie_firma.setText(zapisane["badanie_firma"])
            self._badanie_umowa_dzien.setText(zapisane["badanie_umowa_dzien"])
            self._zarzad.setCurrentIndex(self._zarzad.findData(zapisane["zarzad"]))
            self._czlonkowie.setPlainText(zapisane["czlonkowie_tekst"])

    def wartosci(self) -> dict[str, str]:
        return {
            "podpisal": self._podpisal.text(),
            "dzien": self._dzien.text(),
            "dzialalnosc_dzien": self._dzialalnosc_dzien.text(),
            "badanie_firma": self._badanie_firma.text(),
            "badanie_umowa_dzien": self._badanie_umowa_dzien.text(),
            "zarzad": str(self._zarzad.currentData() or ""),
            "czlonkowie_tekst": self._czlonkowie.toPlainText(),
        }

    def accept(self) -> None:
        if _wymagane(
            self,
            {"Podpisał": self._podpisal.text(), "Data podpisu": self._dzien.text()},
        ):
            super().accept()


class TekstySprawozdaniaDialog(QDialog):
    """Teksty e-Sprawozdania na rok: uproszczenia (P_4), kontynuacja (P_5A), zagrożenie
    kontynuacji z opisem (P_5B, P_5C) i informacja dodatkowa. Człowiek wpisuje je raz w roku;
    usługa odmawia pustych pól i opisu bez zagrożenia `tak`."""

    def __init__(self, parent: QWidget | None = None, *, zapisane: dict[str, str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Teksty e-Sprawozdania")
        self._uproszczenia = QPlainTextEdit()
        self._uproszczenia.setObjectName("teksty_uproszczenia")
        self._kontynuacja = QComboBox()
        self._kontynuacja.setObjectName("teksty_kontynuacja")
        self._kontynuacja.addItem("— wybierz —", "")
        self._kontynuacja.addItem("tak", "tak")
        self._kontynuacja.addItem("nie", "nie")
        self._zagrozenie = QComboBox()
        self._zagrozenie.setObjectName("teksty_zagrozenie")
        self._zagrozenie.addItem("— wybierz —", "")
        self._zagrozenie.addItem("nie", "nie")
        self._zagrozenie.addItem("tak", "tak")
        self._zagrozenie_opis = QPlainTextEdit()
        self._zagrozenie_opis.setObjectName("teksty_zagrozenie_opis")
        self._informacja_dodatkowa = QPlainTextEdit()
        self._informacja_dodatkowa.setObjectName("teksty_informacja_dodatkowa")

        formularz = QFormLayout()
        formularz.addRow("Zastosowane uproszczenia (P_4)", self._uproszczenia)
        formularz.addRow("Sprawozdanie przy założeniu kontynuacji (P_5A)", self._kontynuacja)
        formularz.addRow("Okoliczności zagrażające kontynuacji (P_5B)", self._zagrozenie)
        formularz.addRow("Opis okoliczności (P_5C, tylko przy „tak”)", self._zagrozenie_opis)
        formularz.addRow("Informacja dodatkowa i objaśnienia", self._informacja_dodatkowa)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(_przyciski(self, "Zapisz teksty"))
        if zapisane:
            self._uproszczenia.setPlainText(zapisane["uproszczenia"])
            self._kontynuacja.setCurrentIndex(self._kontynuacja.findData(zapisane["kontynuacja"]))
            self._zagrozenie.setCurrentIndex(self._zagrozenie.findData(zapisane["zagrozenie"]))
            self._zagrozenie_opis.setPlainText(zapisane["zagrozenie_opis"])
            self._informacja_dodatkowa.setPlainText(zapisane["informacja_dodatkowa"])

    def wartosci(self) -> dict[str, str]:
        return {
            "uproszczenia": self._uproszczenia.toPlainText(),
            "kontynuacja": str(self._kontynuacja.currentData() or ""),
            "zagrozenie": str(self._zagrozenie.currentData() or ""),
            "zagrozenie_opis": self._zagrozenie_opis.toPlainText(),
            "informacja_dodatkowa": self._informacja_dodatkowa.toPlainText(),
        }

    def accept(self) -> None:
        if _wymagane(
            self,
            {
                "Zastosowane uproszczenia": self._uproszczenia.toPlainText(),
                "Założenie kontynuacji": str(self._kontynuacja.currentData()),
                "Okoliczności zagrażające kontynuacji": str(self._zagrozenie.currentData()),
                "Informacja dodatkowa": self._informacja_dodatkowa.toPlainText(),
            },
        ):
            super().accept()
