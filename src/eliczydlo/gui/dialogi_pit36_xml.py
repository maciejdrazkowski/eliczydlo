"""Panel „Zeznanie PIT-36 (skala podatkowa)” na ekranie Podatki i jego dialog danych.

Przycisk „Plik XML PIT-36 za rok” woła `polecenia.zapisz_xml_pit36` na wątku
roboczym, czyli tę samą funkcję co CLI `podatki pit36-xml --rok`. Okno niczego
nie liczy: wydruk pokazuje tekst usługi (`polecenia.wydruk_kontrolny_xml_pit36`).
Dane zeznania (adres zamieszkania, małżonek) wpisuje `DialogDanePit36` i zapisuje
je `polecenia.zapisz_dane_pit36`, czyli ta sama funkcja co CLI `podatki
pit36-dane ustaw`. Forma skali i rola JDG pilnuje usługa; jej odmowa wraca
wyjątkiem domenowym i zostaje pod przyciskiem."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera
from eliczydlo.gui.watek_bazy import WatekBazy

if TYPE_CHECKING:
    from eliczydlo.uslugi.podatki import ZeznaniePit36Xml

_POL_XML_PIT36 = "podatki_pit36_xml"
_POL_DANE_PIT36 = "podatki_pit36_dane"

_ZDANIE_PUSTE = (
    "Plik powstaje po kliknięciu: program zapisuje zeznanie PIT-36 za wybrany rok "
    "jako XML wzoru z CRD, sprawdza go schematem XSD i pokazuje wydruk kontrolny. "
    "Przed pierwszym plikiem wpisz dane zeznania (adres, małżonek przy wspólnym rozliczeniu)."
)

#: Pola adresu i małżonka w kolejności formularza; klucze to parametry usługi.
_POLA_ADRESU: tuple[tuple[str, str], ...] = (
    ("wojewodztwo", "Województwo"),
    ("powiat", "Powiat"),
    ("gmina", "Gmina"),
    ("miejscowosc", "Miejscowość"),
    ("kod_pocztowy", "Kod pocztowy"),
    ("ulica", "Ulica (puste, gdy brak)"),
    ("nr_domu", "Nr domu"),
    ("nr_lokalu", "Nr lokalu (puste, gdy brak)"),
)
_POLA_MALZONKA: tuple[tuple[str, str], ...] = (
    ("malzonek_nip", "NIP małżonka"),
    ("malzonek_imie", "Imię małżonka"),
    ("malzonek_nazwisko", "Nazwisko małżonka"),
    ("malzonek_data_urodzenia", "Data urodzenia małżonka (RRRR-MM-DD)"),
    ("malzonek_przychod", "Przychód małżonka ze stosunku pracy (zł)"),
    ("malzonek_koszty", "Koszty uzyskania małżonka (zł)"),
    ("malzonek_zaliczka", "Zaliczka pobrana przez płatnika małżonka (zł, pełne złote)"),
)


class DialogDanePit36(QDialog):
    """Formularz danych zeznania PIT-36. Puste pola małżonka znaczą rozliczenie
    indywidualne; częściowo wypełnione pola odrzuca usługa, nie dialog."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Dane zeznania PIT-36 za {rok}")
        self._pola: dict[str, QLineEdit] = {}

        formularz = QFormLayout()
        for klucz, etykieta in _POLA_ADRESU:
            formularz.addRow(etykieta, self._pole(klucz))
        formularz.addRow(QLabel("Małżonek przy wspólnym rozliczeniu (wszystkie pola puste = rozliczenie indywidualne):"))
        for klucz, etykieta in _POLA_MALZONKA:
            formularz.addRow(etykieta, self._pole(klucz))

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _pole(self, klucz: str) -> QLineEdit:
        pole = QLineEdit()
        pole.setObjectName(f"pit36_dane_{klucz}")
        self._pola[klucz] = pole
        return pole

    def wartosci(self) -> dict[str, str]:
        """Wpisane napisy (bez spacji na brzegach) pod nazwami parametrów usługi."""
        return {klucz: pole.text().strip() for klucz, pole in self._pola.items()}


class PanelXmlPit36(QGroupBox):
    """Grupa „Zeznanie PIT-36 (skala podatkowa)”: rok, przycisk pliku XML,
    przycisk danych zeznania, komunikat (sukces albo odmowa), ścieżka i wydruk."""

    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        rok_domyslny: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Zeznanie PIT-36 (skala podatkowa)", parent)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())
        self._selektor_rok = QSpinBox()
        self._selektor_rok.setRange(2020, 2100)
        self._selektor_rok.setValue(rok_domyslny)
        self._przycisk = QPushButton("Plik XML PIT-36 za rok")
        self._przycisk.setObjectName("pit36_xml_przycisk")
        self._przycisk_dane = QPushButton("Dane zeznania PIT-36…")
        self._przycisk_dane.setObjectName("pit36_dane_przycisk")

        uklad_akcji = QHBoxLayout()
        uklad_akcji.addWidget(QLabel("Rok:"))
        uklad_akcji.addWidget(self._selektor_rok)
        uklad_akcji.addWidget(self._przycisk_dane)
        uklad_akcji.addWidget(self._przycisk)
        uklad_akcji.addStretch()

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._komunikat.setWordWrap(True)
        self._komunikat.setObjectName("pit36_komunikat")
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._wydruk = QPlainTextEdit()
        self._wydruk.setObjectName("pit36_wydruk")
        self._wydruk.setReadOnly(True)
        self._wydruk.setMinimumHeight(160)

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik XML PIT-36")
        self._otworz_plik.setObjectName("pit36_otworz_plik")

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_akcji)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._wydruk)
        self._pokaz_wynik(False)

        self._przycisk.clicked.connect(self._zapisz_plik)
        self._przycisk_dane.clicked.connect(self._zapisz_dane)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_XML_PIT36, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_DANE_PIT36, self._blad)

    def wyczysc(self) -> None:
        """Stan jak po zbudowaniu, też po przełączeniu podmiotu: wydruk jednej firmy
        nie może wisieć pod nazwą drugiej."""
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._wydruk.clear()
        self._pokaz_wynik(False)
        self._przycisk.setEnabled(True)
        self._przycisk_dane.setEnabled(True)

    def _pokaz_wynik(self, widoczny: bool) -> None:
        self._wydruk.setVisible(widoczny)
        self._otworz_plik.setVisible(widoczny)
        if not widoczny:
            self._otworz_plik.ustaw_plik(None)

    def _zapisz_plik(self) -> None:
        rok = self._selektor_rok.value()
        self._przycisk.setEnabled(False)
        self._otworz_plik.ustaw_plik(None)
        self._kontekst.wyslij(
            self._watek,
            _POL_XML_PIT36,
            polecenia.zapisz_xml_pit36,
            rok,
            opis=f"Plik XML zeznania PIT-36 za {rok}",
        )

    def _zapisz_dane(self) -> None:
        rok = self._selektor_rok.value()
        dialog = DialogDanePit36(rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._przycisk_dane.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_DANE_PIT36,
            polecenia.zapisz_dane_pit36,
            rok,
            opis=f"Dane zeznania PIT-36 za {rok}",
            **dialog.wartosci(),
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia == _POL_DANE_PIT36:
            if not self._kontekst.przyjmij(id_polecenia):
                return
            self._przycisk_dane.setEnabled(True)
            self._komunikat.setText("Dane zeznania PIT-36 zapisane. Teraz można zapisać plik XML za rok.")
            return
        if id_polecenia != _POL_XML_PIT36:
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        zeznanie: ZeznaniePit36Xml = wynik  # type: ignore[assignment]
        self._komunikat.setText("Plik zapisany i zwalidowany schematem XSD. Sprawdź wydruk poniżej.")
        self._otworz_plik.ustaw_plik(zeznanie.sciezka)
        self._wydruk.setPlainText(polecenia.wydruk_kontrolny_xml_pit36(zeznanie))
        self._pokaz_wynik(True)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk.setEnabled(True)
        self._przycisk_dane.setEnabled(True)
        # Notatki usługi (np. o poprzednim pliku zmienionym na „.nieaktualny”).
        notatki = "".join(f" {n}" for n in getattr(wyjatek, "__notes__", ()))
        self._komunikat.setText(f"Nie zapisano. {wyjatek}{notatki}")
        self._otworz_plik.ustaw_plik(None)
        self._wydruk.clear()
        self._pokaz_wynik(False)
        pokaz_blad_domenowy(self, wyjatek)
