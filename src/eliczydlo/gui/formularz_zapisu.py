"""Formularz zapisu z pustymi polami, wspólny dla ekranów ksiąg spółki.

Program nie wpisuje wartości za jednostkę: pole wymagane, które zostało puste, zatrzymuje
formularz komunikatem, a lista startuje bez zaznaczenia. Odmowę usługi formularz nie
przechwytuje; pokazuje ją ekran po wysłaniu do wątku bazy.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class Pole:
    """Pole formularza zapisu planu. `klucz` to nazwa parametru adaptera; `wybory` to pary
    (wartość, etykieta) dla pola z listy, a bez nich pole jest tekstowe."""

    klucz: str
    etykieta: str
    podpowiedz: str = ""
    wybory: tuple[tuple[str, str], ...] | None = None
    opcjonalne: bool = False


class FormularzZapisu(QDialog):
    """Formularz z pustymi polami. Program nie wpisuje wartości za jednostkę: puste pole
    wymagane zatrzymuje formularz komunikatem, a lista startuje bez zaznaczenia."""

    def __init__(self, tytul: str, pola: tuple[Pole, ...], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        self._pola = pola
        self._widzety: dict[str, QWidget] = {}
        formularz = QFormLayout()
        for pole in pola:
            widzet: QWidget
            if pole.wybory is None:
                tekst = QLineEdit()
                tekst.setPlaceholderText(pole.podpowiedz)
                widzet = tekst
            else:
                lista = QComboBox()
                for wartosc, etykieta in pole.wybory:
                    lista.addItem(etykieta, userData=wartosc)
                lista.setCurrentIndex(-1)
                widzet = lista
            self._widzety[pole.klucz] = widzet
            formularz.addRow(f"{pole.etykieta}:", widzet)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def wartosci(self) -> dict[str, str]:
        wynik: dict[str, str] = {}
        for klucz, widzet in self._widzety.items():
            if isinstance(widzet, QComboBox):
                dane = widzet.currentData()
                wynik[klucz] = "" if dane is None else str(dane)
            elif isinstance(widzet, QLineEdit):
                wynik[klucz] = widzet.text().strip()
        return wynik

    def _sprobuj_zaakceptowac(self) -> None:
        wartosci = self.wartosci()
        brak = [pole.etykieta for pole in self._pola if not pole.opcjonalne and not wartosci[pole.klucz]]
        if brak:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brak) + ".")
            return
        self.accept()


class _Pozycja(QWidget):
    """Jedna pozycja dekretu: konto, strona Wn albo Ma, kwota i opcjonalny opis. Puste pola
    startują puste; program nie wpisuje ani strony, ani kwoty."""

    def __init__(self, z_opisem: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._konto = QLineEdit()
        self._konto.setPlaceholderText("numer konta")
        self._strona = QComboBox()
        self._strona.addItem("Wn", userData="Wn")
        self._strona.addItem("Ma", userData="Ma")
        self._strona.setCurrentIndex(-1)
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("kwota, ujemna = storno")
        self._opis = QLineEdit() if z_opisem else None
        if self._opis is not None:
            self._opis.setPlaceholderText("opcjonalnie")
        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        for widzet in (self._konto, self._strona, self._kwota, self._opis):
            if widzet is not None:
                uklad.addWidget(widzet)

    def ustaw(self, wartosci: dict[str, str]) -> None:
        """Wpisuje wartości z odrzuconej próby; brak klucza znaczy pole puste."""
        self._konto.setText(wartosci.get("konto", ""))
        self._strona.setCurrentIndex(self._strona.findData(wartosci.get("strona", "")))
        self._kwota.setText(wartosci.get("kwota", ""))
        if self._opis is not None:
            self._opis.setText(wartosci.get("opis", ""))

    def wartosci(self) -> dict[str, str]:
        dane = self._strona.currentData()
        wynik = {
            "konto": self._konto.text().strip(),
            "strona": "" if dane is None else str(dane),
            "kwota": self._kwota.text().strip(),
        }
        if self._opis is not None:
            wynik["opis"] = self._opis.text().strip()
        return wynik


class FormularzDekretu(QDialog):
    """Dekret: pola nagłówka i lista pozycji Wn/Ma, wszystko puste na starcie.

    Formularz sprawdza tylko braki (wymagane pole, pozycja z pustym polem). Nie liczy sumy Wn
    ani Ma: zbilansowanie rozstrzyga usługa, która odmawia dekretu niezbilansowanego, zanim
    cokolwiek trafi do bazy. Pusta pozycja (same puste pola) nie wchodzi do dekretu."""

    def __init__(
        self,
        tytul: str,
        naglowek: tuple[Pole, ...],
        *,
        z_opisem_pozycji: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tytul)
        # Przewijanie z polityką `Ignored` w pionie nie daje oknu żadnej wysokości z układu,
        # więc bez własnego rozmiaru dekret otwierałby się zwinięty, bez nagłówka i pozycji.
        self.resize(760, 640)
        self._naglowek = naglowek
        self._z_opisem = z_opisem_pozycji
        self._widzety: dict[str, QWidget] = {}
        formularz = QFormLayout()
        for pole in naglowek:
            widzet: QWidget
            if pole.wybory is None:
                tekst = QLineEdit()
                tekst.setPlaceholderText(pole.podpowiedz)
                widzet = tekst
            else:
                lista = QComboBox()
                for wartosc, etykieta in pole.wybory:
                    lista.addItem(etykieta, userData=wartosc)
                lista.setCurrentIndex(-1)
                widzet = lista
            self._widzety[pole.klucz] = widzet
            formularz.addRow(f"{pole.etykieta}:", widzet)

        self._pozycje: list[_Pozycja] = []
        self._kontener_pozycji = QVBoxLayout()
        dodaj = QPushButton("Dodaj pozycję")
        dodaj.clicked.connect(self._dodaj_pozycje)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        # Nagłówek i pozycje idą w przewijanie, przyciski zostają poza nim: bilans otwarcia
        # z kilkudziesięcioma kontami nie może wypchnąć OK i Anuluj poza ekran (768 albo 1080 px).
        # `Ignored` w pionie każe layoutowi liczyć wysokość wg małego `minimumSizeHint`
        # przewijania, a nie wg sumy wierszy, tak jak w `kreator_faktury`.
        wnetrze = QWidget()
        uklad_wnetrza = QVBoxLayout(wnetrze)
        uklad_wnetrza.addLayout(formularz)
        uklad_wnetrza.addWidget(
            QLabel("Pozycje: strona Wn albo Ma i kwota. Sumę Wn i Ma sprawdzi usługa przed zapisem.")
        )
        uklad_wnetrza.addLayout(self._kontener_pozycji)
        przewijanie = QScrollArea()
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)
        przewijanie.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Ignored)
        przewijanie.setWidget(wnetrze)

        uklad = QVBoxLayout(self)
        uklad.addWidget(przewijanie)
        uklad.addWidget(dodaj)
        uklad.addWidget(przyciski)
        self._dodaj_pozycje()
        self._dodaj_pozycje()

    def _dodaj_pozycje(self) -> None:
        pozycja = _Pozycja(self._z_opisem)
        self._pozycje.append(pozycja)
        self._kontener_pozycji.addWidget(pozycja)

    def ustaw_wartosci(self, naglowek: dict[str, str], pozycje: list[dict[str, str]]) -> None:
        """Wpisuje wartości z odrzuconej próby, żeby poprawka nie wymagała pisania od nowa.
        Program nie dopisuje nic sam: czego nie ma w słowniku, zostaje puste."""
        for klucz, widzet in self._widzety.items():
            wartosc = naglowek.get(klucz, "")
            if isinstance(widzet, QComboBox):
                widzet.setCurrentIndex(widzet.findData(wartosc))
            elif isinstance(widzet, QLineEdit):
                widzet.setText(wartosc)
        while len(self._pozycje) < len(pozycje):
            self._dodaj_pozycje()
        for numer, pozycja in enumerate(self._pozycje):
            pozycja.ustaw(pozycje[numer] if numer < len(pozycje) else {})

    def wartosci(self) -> tuple[dict[str, str], list[dict[str, str]]]:
        """Pola nagłówka (klucz → tekst) i pozycje niepuste, w kolejności wpisania."""
        naglowek: dict[str, str] = {}
        for klucz, widzet in self._widzety.items():
            if isinstance(widzet, QComboBox):
                dane = widzet.currentData()
                naglowek[klucz] = "" if dane is None else str(dane)
            elif isinstance(widzet, QLineEdit):
                naglowek[klucz] = widzet.text().strip()
        pozycje = [wartosc for wartosc in (p.wartosci() for p in self._pozycje) if any(wartosc.values())]
        return naglowek, pozycje

    def _sprobuj_zaakceptowac(self) -> None:
        naglowek, pozycje = self.wartosci()
        brak = [pole.etykieta for pole in self._naglowek if not pole.opcjonalne and not naglowek[pole.klucz]]
        if brak:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brak) + ".")
            return
        if not pozycje:
            QMessageBox.warning(self, "Brak pozycji", "Dekret musi mieć co najmniej jedną pozycję.")
            return
        for numer, pozycja in enumerate(pozycje, start=1):
            brak_pozycji = [
                etykieta
                for klucz, etykieta in (("konto", "konto"), ("strona", "strona"), ("kwota", "kwota"))
                if not pozycja[klucz]
            ]
            if brak_pozycji:
                QMessageBox.warning(
                    self, "Brak danych", f"Uzupełnij pozycję {numer}: " + ", ".join(brak_pozycji) + "."
                )
                return
        self.accept()

