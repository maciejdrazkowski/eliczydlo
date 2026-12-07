"""Ekran „Podatki > Ryczałt": ewidencja przychodów ryczałtowca i JPK_EWP(4).

Ta sama droga usługowa co strona (`/ryczalt`) i CLI `ryczalt`: okno woła
funkcje z `klienci/polecenia.py`, a wątek bazy dokłada `cfg`, `conn` i
`kontekst`. Odmowa usługi (punkt poza wersją, zła kwota, okres bez wpisów)
wraca jako wyjątek domenowy i pokazuje się w oknie komunikatu.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.ryczalt import EwidencjaRyczaltu, PrzychodRyczaltu, WynikJpkEwp, punkty_do_wyboru

_POL_LISTA = "ryczalt_ewidencja"
_POL_DODAJ = "ryczalt_dodaj_przychod"
_POL_JPK = "ryczalt_jpk_ewp"

_KOLUMNY = (
    "Data uzyskania",
    "Wpisano",
    "Punkt",
    "Stawka",
    "Kwota",
    "Numer dowodu",
)


def _owin(uklad: QHBoxLayout) -> QWidget:
    """Owija poziomy pasek przycisków w `QWidget`, żeby dało się go dodać do `Karta.dodaj`."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


class _PrzychodDialog(QDialog):
    """Formularz przychodu: te same pola co CLI `ryczalt przychod dodaj` i strona."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dopisz przychód ryczałtowca")

        self._data = QDateEdit(QDate.currentDate())
        self._data.setCalendarPopup(True)
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("1234,56")
        self._punkt = QComboBox()
        for punkt, etykieta in punkty_do_wyboru():
            self._punkt.addItem(etykieta, punkt)
        self._dowod = QLineEdit()

        formularz = QFormLayout()
        formularz.addRow("Data uzyskania przychodu", self._data)
        formularz.addRow("Kwota (zł)", self._kwota)
        formularz.addRow("Punkt art. 12 ust. 1", self._punkt)
        formularz.addRow("Numer dowodu (np. faktury)", self._dowod)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def data(self) -> date:
        return self._data.date().toPython()

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def punkt(self) -> str:
        return str(self._punkt.currentData())

    def dowod(self) -> str:
        return self._dowod.text().strip()


class _OkresJpkDialog(QDialog):
    """Okres JPK_EWP(4): początek i koniec, obie daty włącznie."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("JPK_EWP(4) za okres")

        dzisiaj = QDate.currentDate()
        self._od = QDateEdit(QDate(dzisiaj.year(), 1, 1))
        self._od.setCalendarPopup(True)
        self._do = QDateEdit(dzisiaj)
        self._do.setCalendarPopup(True)

        formularz = QFormLayout()
        formularz.addRow("Początek okresu", self._od)
        formularz.addRow("Koniec okresu", self._do)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def od(self) -> date:
        return self._od.date().toPython()

    def do(self) -> date:
        return self._do.date().toPython()


class EkranRyczalt(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._rok = date.today().year

        self._naglowek = naglowek_ekranu("Podatki — Ryczałt od przychodów ewidencjonowanych")
        self._zaslona = NakladkaZajetosci(self)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(list(_KOLUMNY))
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)

        self._suma = QLabel()
        self._suma.setWordWrap(True)

        self._przycisk_przychod = QPushButton("+ Dopisz przychód…")
        self._przycisk_przychod.setProperty("rola", "glowny")
        self._przycisk_przychod.clicked.connect(self._dopisz_przychod)
        self._przycisk_jpk = QPushButton("JPK_EWP(4)…")
        self._przycisk_jpk.clicked.connect(self._jpk_ewp)

        pasek_akcji = QHBoxLayout()
        pasek_akcji.addWidget(self._przycisk_przychod)
        pasek_akcji.addWidget(self._przycisk_jpk)
        pasek_akcji.addStretch()

        karta = Karta(f"Ewidencja {self._rok}")
        karta.dodaj(_owin(pasek_akcji))
        karta.dodaj(self._tabela)
        karta.dodaj(self._suma)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(karta)

        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (_POL_LISTA, _POL_DODAJ, _POL_JPK):
            router.zarejestruj(id_polecenia, self._blad)

        # Po podłączeniu sygnałów i routera, jak w `rachunki_bankowe`: odpowiedź
        # nie może wrócić przed słuchaczem.
        self._pokaz()

    # --- pobieranie danych ---

    def _pokaz(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_ewidencje_ryczalt, self._rok)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._zaslona.ukryj()
        self._tabela.setRowCount(0)
        self._suma.clear()
        self._pokaz()

    def _pokaz_dane(self, ewidencja: EwidencjaRyczaltu) -> None:
        self._tabela.setRowCount(len(ewidencja.wiersze))
        for i, w in enumerate(ewidencja.wiersze):
            kolumny = (
                w.data_uzyskania.isoformat(),
                w.data_wpisu.isoformat(),
                w.punkt,
                f"{w.stawka_procent} %",
                formatuj_kwote(w.kwota),
                w.numer_dowodu,
            )
            for kolumna, tekst in enumerate(kolumny):
                self._tabela.setItem(i, kolumna, QTableWidgetItem(tekst))
        self._suma.setText(
            f"Wpisów: {len(ewidencja.wiersze)}. Suma przychodów {self._rok}: {formatuj_kwote(ewidencja.suma)}."
        )
        self._ustaw_zajety(False)

    # --- polecenia ---

    def _dopisz_przychod(self) -> None:
        dialog = _PrzychodDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.dodaj_przychod_ryczalt,
            data_uzyskania=dialog.data(),
            kwota=dialog.kwota(),
            punkt=dialog.punkt(),
            numer_dowodu=dialog.dowod(),
        )

    def _jpk_ewp(self) -> None:
        dialog = _OkresJpkDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_JPK,
            polecenia.zapisz_jpk_ewp,
            od=dialog.od(),
            do=dialog.do(),
        )

    # --- odpowiedzi ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DODAJ:
            wpis: PrzychodRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zapisano przychód",
                f"Zapisano wpis nr {wpis.id}: punkt {wpis.punkt}, stawka {wpis.stawka_procent} %, "
                f"kwota {formatuj_kwote(wpis.kwota)}.",
            )
            self._pokaz()
        elif id_polecenia == _POL_JPK:
            plik: WynikJpkEwp = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "JPK_EWP(4) zapisany",
                f"Plik {plik.sciezka.name}: wierszy {plik.liczba_wierszy}, suma przychodów "
                f"{formatuj_kwote(plik.suma)}. Plik nie został wysłany do urzędu.",
            )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_przychod.setEnabled(not zajety)
        self._przycisk_jpk.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Trwa operacja…")
        else:
            self._zaslona.ukryj()
