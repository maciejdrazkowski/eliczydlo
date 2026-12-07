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
    QCheckBox,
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
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.ryczalt import EwidencjaRyczaltu, PrzychodRyczaltu, WynikJpkEwp, punkty_do_wyboru

_POL_LISTA = "ryczalt_ewidencja"
_POL_DODAJ = "ryczalt_dodaj_przychod"
_POL_JPK = "ryczalt_jpk_ewp"
_POL_KORYGUJ = "ryczalt_korekta"

_KOLUMNY = (
    "Nr",
    "Data uzyskania",
    "Wpisano",
    "Punkt",
    "Stawka",
    "Kwota",
    "Numer dowodu",
    "Korekta wpisu",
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
        self._wpis_inny, self._data_wpisu = _pole_daty_wpisu()

        formularz = QFormLayout()
        formularz.addRow("Data uzyskania przychodu", self._data)
        formularz.addRow("Kwota (zł)", self._kwota)
        formularz.addRow("Punkt art. 12 ust. 1", self._punkt)
        formularz.addRow("Numer dowodu (np. faktury)", self._dowod)
        formularz.addRow(self._wpis_inny, self._data_wpisu)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def data(self) -> date:
        return _data_z_pola(self._data)

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def punkt(self) -> str:
        return str(self._punkt.currentData())

    def dowod(self) -> str:
        return self._dowod.text().strip()

    def data_wpisu(self) -> date | None:
        return _data_wpisu_z_pola(self._wpis_inny, self._data_wpisu)


class _KorektaDialog(QDialog):
    """Korekta wpisu: nr wpisu z kolumny „Nr”, kwota dodatnia (program zapisze ją ze znakiem minus)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Skoryguj wpis ryczałtu")

        self._nr = QLineEdit()
        self._nr.setPlaceholderText("np. 12")
        self._kwota = QLineEdit()
        self._kwota.setPlaceholderText("1234,56")
        self._data = QDateEdit(QDate.currentDate())
        self._data.setCalendarPopup(True)
        self._dowod = QLineEdit()
        self._wpis_inny, self._data_wpisu = _pole_daty_wpisu()

        formularz = QFormLayout()
        formularz.addRow("Nr wpisu korygowanego (kolumna Nr)", self._nr)
        formularz.addRow("Kwota korekty (zł, dodatnia)", self._kwota)
        formularz.addRow("Data uzyskania korekty", self._data)
        formularz.addRow("Numer dowodu korekty", self._dowod)
        formularz.addRow(self._wpis_inny, self._data_wpisu)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def nr(self) -> str:
        return self._nr.text().strip()

    def kwota(self) -> str:
        return self._kwota.text().strip()

    def data(self) -> date:
        return _data_z_pola(self._data)

    def dowod(self) -> str:
        return self._dowod.text().strip()

    def data_wpisu(self) -> date | None:
        return _data_wpisu_z_pola(self._wpis_inny, self._data_wpisu)


class _OkresJpkDialog(QDialog):
    """Okres JPK_EWP(4): początek i koniec, obie daty włącznie."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"JPK_EWP(4) za {rok} r.")

        # Domyślny okres to rok z nagłówka: od 1 stycznia, do końca roku albo dziś, jeśli rok trwa.
        dzisiaj = QDate.currentDate()
        koniec_roku = QDate(rok, 12, 31)
        self._od = QDateEdit(QDate(rok, 1, 1))
        self._od.setCalendarPopup(True)
        self._do = QDateEdit(koniec_roku if koniec_roku < dzisiaj else dzisiaj)
        self._do.setCalendarPopup(True)
        self._pierwsze = QCheckBox("Pierwsze złożenie (CelZlozenia 1): tylko za pełny, zakończony rok z obowiązkiem")
        self._korekta = QCheckBox("Korekta (CelZlozenia 2): tylko za rok z pierwszym plikiem w dzienniku")

        formularz = QFormLayout()
        formularz.addRow("Początek okresu", self._od)
        formularz.addRow("Koniec okresu", self._do)
        formularz.addRow(self._pierwsze)
        formularz.addRow(self._korekta)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def od(self) -> date:
        return _data_z_pola(self._od)

    def do(self) -> date:
        return _data_z_pola(self._do)

    def pierwsze_zlozenie(self) -> bool:
        return self._pierwsze.isChecked()

    def korekta(self) -> bool:
        return self._korekta.isChecked()


def _data_z_pola(pole: QDateEdit) -> date:
    """`QDate.toPython()` w stubach PySide6 to `object` (jedna sygnatura dla QDate, QDateTime
    i QTime). `assert` zawęża to do `date` w runtime, tak jak w `gui/kreator_faktury.py`."""
    wynik = pole.date().toPython()
    assert isinstance(wynik, date)
    return wynik


def tekst_jpk_zapisany(plik: WynikJpkEwp) -> str:
    """Komunikat po zapisie pliku: wiersze, suma i CelZlozenia, żeby użytkownik widział,
    czy plik jest pierwszym złożeniem, czy na żądanie. Program niczego nie wysyła."""
    return (
        f"Plik {plik.sciezka.name}: wierszy {plik.liczba_wierszy}, suma przychodów "
        f"{formatuj_kwote(plik.suma)}, CelZlozenia {plik.cel_zlozenia}. "
        "Plik nie został wysłany do urzędu."
    )


def _pole_daty_wpisu() -> tuple[QCheckBox, QDateEdit]:
    """Domyślnie data wpisu to dziś. Zaznaczenie pozwala podać inną (wpis zaległy)."""
    wpis_inny = QCheckBox("Data wpisu inna niż dziś (wpis zaległy)")
    data_wpisu = QDateEdit(QDate.currentDate())
    data_wpisu.setCalendarPopup(True)
    data_wpisu.setEnabled(False)
    wpis_inny.toggled.connect(data_wpisu.setEnabled)
    return wpis_inny, data_wpisu


def _data_wpisu_z_pola(wpis_inny: QCheckBox, data_wpisu: QDateEdit) -> date | None:
    return _data_z_pola(data_wpisu) if wpis_inny.isChecked() else None


class EkranRyczalt(QWidget):
    """Rok ewidencji bierze się z nagłówka (`stan.rok_podatkowy`), jak na ekranie Podatki.
    Dane ćciągane są w `odswiez`, które woła `OknoGlowne._odswiez_dane`. Konstruktor
    niczego nie zleca: wtedy powłoka okna jeszcze nie jest podpięta i wątek dostałby prywatną."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._stan = stan
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._rok = stan.rok_podatkowy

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
        self._przycisk_korekta = QPushButton("Skoryguj wpis…")
        self._przycisk_korekta.clicked.connect(self._skoryguj)
        self._przycisk_jpk = QPushButton("JPK_EWP(4)…")
        self._przycisk_jpk.clicked.connect(self._jpk_ewp)

        pasek_akcji = QHBoxLayout()
        pasek_akcji.addWidget(self._przycisk_przychod)
        pasek_akcji.addWidget(self._przycisk_korekta)
        pasek_akcji.addWidget(self._przycisk_jpk)
        pasek_akcji.addStretch()

        karta = Karta(f"Ewidencja {self._rok}")
        self.tytul_karty = karta.tytul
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
        for id_polecenia in (_POL_LISTA, _POL_DODAJ, _POL_KORYGUJ, _POL_JPK):
            router.zarejestruj(id_polecenia, self._blad)

    # --- pobieranie danych ---

    def odswiez(self) -> None:
        """Wołane przez `OknoGlowne._odswiez_dane` po starcie i po zmianie roku w nagłówku."""
        self._rok = self._stan.rok_podatkowy
        if self.tytul_karty is not None:
            self.tytul_karty.setText(f"Ewidencja {self._rok}")
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_ewidencje_ryczalt, self._rok)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._zaslona.ukryj()
        self._tabela.setRowCount(0)
        self._suma.clear()
        self.odswiez()

    def _pokaz_dane(self, ewidencja: EwidencjaRyczaltu) -> None:
        self._tabela.setRowCount(len(ewidencja.wiersze))
        for i, w in enumerate(ewidencja.wiersze):
            kolumny = (
                str(w.id),
                w.data_uzyskania.isoformat(),
                w.data_wpisu.isoformat(),
                w.punkt,
                f"{w.stawka_procent} %",
                formatuj_kwote(w.kwota),
                w.numer_dowodu,
                "" if w.korygowany_id is None else f"nr {w.korygowany_id}",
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
            data_wpisu=dialog.data_wpisu(),
        )

    def _skoryguj(self) -> None:
        dialog = _KorektaDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            nr = int(dialog.nr())
        except ValueError:
            QMessageBox.warning(self, "Skoryguj wpis", "Nr wpisu musi być liczbą z kolumny „Nr”.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_KORYGUJ,
            polecenia.skoryguj_przychod_ryczalt,
            id_wpisu=nr,
            kwota=dialog.kwota(),
            numer_dowodu=dialog.dowod(),
            data_uzyskania=dialog.data(),
            data_wpisu=dialog.data_wpisu(),
        )

    def _jpk_ewp(self) -> None:
        dialog = _OkresJpkDialog(self._rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_JPK,
            polecenia.zapisz_jpk_ewp,
            od=dialog.od(),
            do=dialog.do(),
            pierwsze_zlozenie=dialog.pierwsze_zlozenie(),
            korekta=dialog.korekta(),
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
            self.odswiez()
        elif id_polecenia == _POL_KORYGUJ:
            korekta: PrzychodRyczaltu = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zapisano korektę",
                f"Korekta nr {korekta.id} wpisu nr {korekta.korygowany_id} na kwotę "
                f"{formatuj_kwote(-korekta.kwota)}.",
            )
            self.odswiez()
        elif id_polecenia == _POL_JPK:
            plik: WynikJpkEwp = wynik  # type: ignore[assignment]
            self._ustaw_zajety(False)
            QMessageBox.information(self, "JPK_EWP(4) zapisany", tekst_jpk_zapisany(plik))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_przychod.setEnabled(not zajety)
        self._przycisk_korekta.setEnabled(not zajety)
        self._przycisk_jpk.setEnabled(not zajety)
        if zajety:
            self._zaslona.pokaz("Trwa operacja…")
        else:
            self._zaslona.ukryj()
