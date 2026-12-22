"""Okno wysyłki zeznania do TESTOWEJ bramki e-Deklaracji (ścieżka
F-C) i opis wyniku bramki dla ekranu Podatki.

`WysylkaTestowaEDeklaracjiDialog` zbiera trzy rzeczy PRZED wywołaniem
`polecenia.wyslij_zeznanie_testowo_edeklaracje` (wątek roboczy): plik XML
zeznania, kwotę przychodu z danych autoryzujących i okres (rok zeznania).
Kwota nie ma wartości domyślnej (AGENTS.md, reguła 5): pole startuje puste, a
bez niego okno nie przyjmie formularza. Dialog niczego nie sprawdza po
swojemu poza tym, czy pola nie są puste — postać kwoty, plik i dokument
ocenia usługa przed jakimkolwiek zapisem i połączeniem.

Kwota żyje wyłącznie w polu tego okna i w jednym zleceniu wątku: ekran nie
zapamiętuje jej po wysyłce, a pole jest maskowane jak hasło (dane
autoryzujące wystarczają do złożenia deklaracji za podatnika).

Środowisko jest na sztywno testowe (adapter nie ma parametru środowiska):
wysyłka testowa nie jest złożeniem i nie tworzy wiersza w rejestrze
złożeń, co okno mówi przed wysyłką i pod każdym wynikiem."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.gui.pliki_zdalne import opis_pliku
from eliczydlo.gui.stan_aplikacji import dolna_granica_roku

if TYPE_CHECKING:
    from eliczydlo.uslugi.edeklaracje import WynikWyslania

#: Zdanie nad formularzem i pod każdym wynikiem: UPO testowe wygląda jak
#: prawdziwe, a złożeniem nie jest.
NIE_JEST_ZLOZENIEM = (
    "ŚRODOWISKO TESTOWE bramki e-Deklaracji. Wysyłka sprawdza plik i ścieżkę "
    "wysyłki; to NIE jest złożenie zeznania w urzędzie i nie ma wpisu w "
    "rejestrze złożeń."
)


_SPRAWDZ = "Sprawdź status przyciskiem „Sprawdź status w bramce testowej”."


def opis_wyniku(wynik: WynikWyslania, *, tryb_zdalny: bool) -> str:
    """Wynik bramki zdaniami, według `WynikWyslania.stan` (ten sam podział co
    `edeklaracje wyslij`): UPO, odrzucenie z kodem, błąd 1xx, UPO jeszcze
    niedostępne, dokument w toku albo kod, którego program nie obsługuje.
    Same pola wyniku, bez liczenia. UPO przez `opis_pliku`: w trybie zdalnym
    nazwa pliku „na serwerze”."""
    kod = f"{wynik.status} — {wynik.status_opis}"
    stan = wynik.stan
    if stan == "przyjete":
        upo = opis_pliku(wynik.sciezka_upo, tryb_zdalny=tryb_zdalny) if wynik.sciezka_upo else None
        tresc = (
            f"Bramka testowa przyjęła dokument (numer referencyjny {wynik.ref_id}).\n"
            f"UPO testowe zapisane: {upo}"
        )
    elif stan == "blad_zapisu_upo":
        tresc = (
            f"Bramka testowa przyjęła dokument (numer referencyjny {wynik.ref_id}), ale pliku UPO "
            f"nie zapisano: {wynik.blad_zapisu_upo}.\n"
            "Pobierz UPO ponownie poleceniem `edeklaracje status` z wiersza poleceń."
        )
    elif stan == "odrzucone":
        tresc = f"Bramka testowa ODRZUCIŁA dokument: kod {kod}.\nNumer referencyjny: {wynik.ref_id}."
    elif stan == "blad_zadania":
        tresc = (
            f"Bramka zgłosiła błąd komunikatu albo serwera (kod {kod}); to nie jest odrzucenie dokumentu.\n"
            f"Numer referencyjny: {wynik.ref_id}. {_SPRAWDZ}"
        )
    elif stan == "upo_niedostepne":
        tresc = (
            f"Przetwarzanie zakończone, ale UPO jeszcze niedostępne: kod {kod}.\n"
            f"Numer referencyjny: {wynik.ref_id}. {_SPRAWDZ}"
        )
    elif stan == "w_trakcie":
        tresc = (
            f"Dokument jest jeszcze przetwarzany: kod {kod}.\n"
            f"Numer referencyjny: {wynik.ref_id}. {_SPRAWDZ}"
        )
    else:
        tresc = (
            f"Bramka zwróciła status {kod}, którego program nie obsługuje.\n"
            f"Numer referencyjny: {wynik.ref_id}. {_SPRAWDZ}"
        )
    return f"{tresc}\n{NIE_JEST_ZLOZENIEM}"


class WysylkaTestowaEDeklaracjiDialog(QDialog):
    def __init__(
        self,
        *,
        rok_zeznania: int,
        rok_kwoty: int,
        katalog_startowy: Path,
        plik_startowy: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wyślij do bramki testowej e-Deklaracji")
        self._katalog_startowy = katalog_startowy

        baner = QLabel(NIE_JEST_ZLOZENIEM)
        baner.setWordWrap(True)
        baner.setObjectName("edeklaracje_baner_test")

        self._pole_plik = QLineEdit()
        self._pole_plik.setObjectName("edeklaracje_plik")
        self._pole_plik.setPlaceholderText("plik XML zeznania")
        if plik_startowy is not None:
            self._pole_plik.setText(str(plik_startowy))
        przycisk_wybierz = QPushButton("Wybierz…")
        przycisk_wybierz.clicked.connect(self._wybierz_plik)
        rzad_pliku = QHBoxLayout()
        rzad_pliku.addWidget(self._pole_plik)
        rzad_pliku.addWidget(przycisk_wybierz)

        self._pole_kwota = QLineEdit()
        self._pole_kwota.setObjectName("edeklaracje_kwota")
        self._pole_kwota.setEchoMode(QLineEdit.EchoMode.Password)
        self._pole_kwota.setPlaceholderText("np. 0 albo 123.50")
        podpowiedz_kwoty = QLabel(
            f"Kwota przychodu z zeznania za rok {rok_kwoty} (rok składania minus 2). "
            "Pole obowiązkowe, bez wartości domyślnej."
        )
        podpowiedz_kwoty.setWordWrap(True)
        podpowiedz_kwoty.setObjectName("edeklaracje_podpowiedz_kwoty")

        self._pole_okres = QSpinBox()
        self._pole_okres.setObjectName("edeklaracje_okres")
        self._pole_okres.setRange(dolna_granica_roku(rok_zeznania), 2100)
        self._pole_okres.setValue(rok_zeznania)

        formularz = QFormLayout()
        formularz.addRow("Plik zeznania:", rzad_pliku)
        formularz.addRow("Kwota autoryzująca:", self._pole_kwota)
        formularz.addRow("", podpowiedz_kwoty)
        formularz.addRow("Okres (rok zeznania):", self._pole_okres)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self._przycisk_wyslij = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        self._przycisk_wyslij.setText("Wyślij do bramki testowej")
        self._przycisk_wyslij.setProperty("rola", "glowny")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.accepted.connect(self._przyjmij)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(baner)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _wybierz_plik(self) -> None:
        sciezka, _ = QFileDialog.getOpenFileName(
            self, "Plik XML zeznania", str(self._katalog_startowy), "Pliki XML (*.xml)"
        )
        if sciezka:
            self._pole_plik.setText(sciezka)

    def _przyjmij(self) -> None:
        brak = []
        if not self._pole_plik.text().strip():
            brak.append("plik XML zeznania")
        if not self._pole_kwota.text().strip():
            brak.append("kwota przychodu z danych autoryzujących")
        if brak:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brak) + ".")
            return
        self.accept()

    def sciezka_xml(self) -> Path:
        return Path(self._pole_plik.text().strip())

    def kwota_przychodu(self) -> str:
        """Napis z pola, bez parsowania: postać kwoty ocenia usługa."""
        return self._pole_kwota.text()

    def okres(self) -> str:
        return str(self._pole_okres.value())

    def wyczysc_kwote(self) -> None:
        self._pole_kwota.clear()
