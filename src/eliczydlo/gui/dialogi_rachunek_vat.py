"""Rachunek VAT z ekranu Skrzynka pracy: wnioski o przekazanie środków (art. 108b ustawy o VAT) i zapłaty
z rachunku VAT przed terminem (art. 108d).

Dialog wywołuje te same funkcje co CLI `podatki rachunek-vat` i strona (`klienci.polecenia`). Pola
formularzy startują puste: program nie zgaduje kwoty, daty, rachunku ani stopy referencyjnej NBP.
Termin postanowienia i termin zapłaty liczy program, więc nie ma ich w formularzu.
"""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.rachunek_vat import ObnizenieVat, WniosekRachunekVat, WynikObnizenia

_POL_LISTA_WNIOSKOW = "rachunek_vat_wnioski_lista"
_POL_LISTA_OBNIZEN = "rachunek_vat_obnizenia_lista"
_POL_WNIOSEK = "rachunek_vat_wniosek_dodaj"
_POL_POSTANOWIENIE = "rachunek_vat_postanowienie"
_POL_OBNIZENIE = "rachunek_vat_obnizenie_dodaj"
_POL_USUN_OBNIZENIE = "rachunek_vat_obnizenie_usun"
_POL_USUN_WNIOSEK = "rachunek_vat_wniosek_usun"

_KOLUMNY_WNIOSKOW = (
    "Wniosek",
    "Z rachunku VAT",
    "Na rachunek",
    "Kwota",
    "Złożono",
    "Termin postanowienia",
    "Wynik",
    "Przekazano",
)
_KOLUMNY_OBNIZEN = ("Okres", "Zobowiązanie", "Zapłata", "Termin", "Dni", "Stopa r, %", "Źródło stopy", "Obniżenie S")

_OPIS_EKRANU = (
    "Wniosek o przekazanie środków z rachunku VAT ma 60 dni na postanowienie naczelnika (art. 108b ust. 3). "
    "Wniosek bez postanowienia po terminie jest w Skrzynce jako pozycja. Zapłata podatku z rachunku VAT przed "
    "terminem obniża zobowiązanie o S = Z x r x n / 360 (art. 108d); stopę r wpisuje właściciel razem ze źródłem."
)


def _tekst_lub_brak(tekst: str) -> str | None:
    """Pole puste to brak wartości, a nie napis pusty."""
    return tekst.strip() or None


def _wiersz(etykieta: str, pole: QWidget) -> QHBoxLayout:
    wiersz = QHBoxLayout()
    wiersz.addWidget(QLabel(etykieta))
    wiersz.addWidget(pole, 1)
    return wiersz


def _przyciski(dialog: QDialog) -> QDialogButtonBox:
    przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    przyciski.accepted.connect(dialog.accept)
    przyciski.rejected.connect(dialog.reject)
    return przyciski


class DialogWniosekRachunekVat(QDialog):
    """Wniosek o przekazanie środków (art. 108b ust. 1 i 2). Pola startują puste."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wniosek o przekazanie środków z rachunku VAT")
        self.setMinimumWidth(520)
        self._rachunek_vat = QLineEdit()
        self._rachunek_vat.setObjectName("rachunek_vat_pole_rachunek")
        self._na_rachunek = QLineEdit()
        self._na_rachunek.setObjectName("rachunek_vat_pole_na_rachunek")
        self._na_rachunek.setPlaceholderText("rachunek rozliczeniowy albo SKOK")
        self._kwota = QLineEdit()
        self._kwota.setObjectName("rachunek_vat_pole_kwota")
        self._data_zlozenia = QLineEdit()
        self._data_zlozenia.setObjectName("rachunek_vat_pole_data_zlozenia")
        self._data_zlozenia.setPlaceholderText("RRRR-MM-DD")

        uklad = QVBoxLayout(self)
        uklad.addLayout(_wiersz("Rachunek VAT:", self._rachunek_vat))
        uklad.addLayout(_wiersz("Na rachunek:", self._na_rachunek))
        uklad.addLayout(_wiersz("Kwota, w zł:", self._kwota))
        uklad.addLayout(_wiersz("Data złożenia:", self._data_zlozenia))
        uklad.addWidget(_przyciski(self))

    def wartosci(self) -> dict[str, object]:
        """Pola pod nazwami parametrów `polecenia.dodaj_wniosek_rachunek_vat` (bez `cfg`, `conn`, `kontekst`)."""
        return {
            "rachunek_vat": self._rachunek_vat.text().strip(),
            "rachunek_docelowy": self._na_rachunek.text().strip(),
            "kwota": self._kwota.text().strip(),
            "data_zlozenia": self._data_zlozenia.text().strip(),
        }


class DialogPostanowienie(QDialog):
    """Postanowienie naczelnika (zgoda z kwotą) albo decyzja odmowna. Data i wynik wpisuje właściciel."""

    def __init__(self, opis: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Postanowienie o przekazaniu środków")
        self.setMinimumWidth(480)
        self._data = QLineEdit()
        self._data.setObjectName("rachunek_vat_postanowienie_data")
        self._data.setPlaceholderText("RRRR-MM-DD")
        self._wynik = QComboBox()
        self._wynik.setObjectName("rachunek_vat_postanowienie_wynik")
        self._wynik.addItem("wybierz wynik", "")
        self._wynik.addItem("zgoda", "zgoda")
        self._wynik.addItem("odmowa", "odmowa")
        self._kwota = QLineEdit()
        self._kwota.setObjectName("rachunek_vat_postanowienie_kwota")
        self._kwota.setPlaceholderText("kwota z postanowienia, tylko przy zgodzie")

        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel(opis))
        uklad.addLayout(_wiersz("Data postanowienia:", self._data))
        uklad.addLayout(_wiersz("Wynik:", self._wynik))
        uklad.addLayout(_wiersz("Kwota przekazana, w zł:", self._kwota))
        uklad.addWidget(_przyciski(self))

    def wartosci(self) -> dict[str, object]:
        """Pola pod nazwami parametrów `polecenia.zapisz_postanowienie_rachunek_vat` (bez `wniosek_id`, `cfg`, `conn`, `kontekst`)."""
        return {
            "data_postanowienia": self._data.text().strip(),
            "wynik": str(self._wynik.currentData()),
            "kwota_przekazana": _tekst_lub_brak(self._kwota.text()),
        }


class DialogObnizenie(QDialog):
    """Zapłata podatku z rachunku VAT przed terminem (art. 108d). Termin liczy program z okresu."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zapłata z rachunku VAT przed terminem")
        self.setMinimumWidth(520)
        self._okres = QLineEdit()
        self._okres.setObjectName("rachunek_vat_obnizenie_okres")
        self._okres.setPlaceholderText("RRRR-MM")
        self._zobowiazanie = QLineEdit()
        self._zobowiazanie.setObjectName("rachunek_vat_obnizenie_zobowiazanie")
        self._zobowiazanie.setPlaceholderText("Z: zobowiązanie z deklaracji przed obniżeniem, w zł")
        self._data_zaplaty = QLineEdit()
        self._data_zaplaty.setObjectName("rachunek_vat_obnizenie_data_zaplaty")
        self._data_zaplaty.setPlaceholderText("RRRR-MM-DD, dzień obciążenia rachunku VAT")
        self._stopa = QLineEdit()
        self._stopa.setObjectName("rachunek_vat_obnizenie_stopa")
        self._stopa.setPlaceholderText("np. 5,75: stopa obowiązująca na dwa dni robocze przed dniem zapłaty")
        self._zrodlo = QLineEdit()
        self._zrodlo.setObjectName("rachunek_vat_obnizenie_zrodlo")
        self._zrodlo.setPlaceholderText("komunikat NBP z datą obowiązywania stopy")
        # Obniżenie przysługuje tylko przy całej zapłacie z rachunku VAT, więc program pyta, a nie zakłada.
        self._w_calosci = QCheckBox("Całe zobowiązanie zapłacono z rachunku VAT (art. 108d)")
        self._w_calosci.setObjectName("rachunek_vat_obnizenie_w_calosci")

        uklad = QVBoxLayout(self)
        uklad.addLayout(_wiersz("Okres:", self._okres))
        uklad.addLayout(_wiersz("Zobowiązanie, w zł:", self._zobowiazanie))
        uklad.addLayout(_wiersz("Data zapłaty:", self._data_zaplaty))
        uklad.addLayout(_wiersz("Stopa referencyjna NBP, %:", self._stopa))
        uklad.addLayout(_wiersz("Źródło stopy:", self._zrodlo))
        uklad.addWidget(self._w_calosci)
        uklad.addWidget(_przyciski(self))

    def wartosci(self) -> dict[str, object]:
        """Pola pod nazwami parametrów `polecenia.dodaj_obnizenie_zobowiazania_vat` (bez `cfg`, `conn`, `kontekst`)."""
        return {
            "okres": self._okres.text().strip(),
            "zobowiazanie": self._zobowiazanie.text().strip(),
            "data_zaplaty": self._data_zaplaty.text().strip(),
            "stopa_procent": self._stopa.text().strip(),
            "zrodlo_stopy": self._zrodlo.text().strip(),
            "w_calosci_z_rachunku_vat": self._w_calosci.isChecked(),
        }


class DialogRachunekVat(QDialog):
    """Rejestr wniosków i zapłat z rachunku VAT z przyciskami dodania i postanowienia."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rachunek VAT")
        self.setMinimumSize(980, 480)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self._wyczysc())

        opis = QLabel(_OPIS_EKRANU)
        opis.setWordWrap(True)

        self._wnioski = self._tabela("rachunek_vat_wnioski_tabela", _KOLUMNY_WNIOSKOW)
        self._wnioski.itemSelectionChanged.connect(self._zaznaczenie_zmienione)
        self._obnizenia = self._tabela("rachunek_vat_obnizenia_tabela", _KOLUMNY_OBNIZEN)
        self._obnizenia.itemSelectionChanged.connect(self._zaznaczenie_obnizenia_zmienione)

        self._przycisk_wniosek = QPushButton("Dodaj wniosek…")
        self._przycisk_wniosek.setObjectName("rachunek_vat_przycisk_wniosek")
        self._przycisk_postanowienie = QPushButton("Zapisz postanowienie…")
        self._przycisk_postanowienie.setObjectName("rachunek_vat_przycisk_postanowienie")
        self._przycisk_postanowienie.setEnabled(False)
        self._przycisk_obnizenie = QPushButton("Zapłata z rachunku VAT…")
        self._przycisk_obnizenie.setObjectName("rachunek_vat_przycisk_obnizenie")
        self._przycisk_wniosek.clicked.connect(self._dodaj_wniosek)
        self._przycisk_postanowienie.clicked.connect(self._zapisz_postanowienie)
        self._przycisk_obnizenie.clicked.connect(self._dodaj_obnizenie)
        self._przycisk_usun_obnizenie = QPushButton("Usuń wpis obniżenia…")
        self._przycisk_usun_obnizenie.setObjectName("rachunek_vat_przycisk_usun_obnizenie")
        self._przycisk_usun_obnizenie.setEnabled(False)
        self._przycisk_usun_obnizenie.clicked.connect(self._usun_obnizenie)
        self._przycisk_usun_wniosek = QPushButton("Usuń wniosek…")
        self._przycisk_usun_wniosek.setObjectName("rachunek_vat_przycisk_usun_wniosek")
        self._przycisk_usun_wniosek.setEnabled(False)
        self._przycisk_usun_wniosek.clicked.connect(self._usun_wniosek)

        self._komunikat = QLabel("")
        self._komunikat.setObjectName("rachunek_vat_komunikat")
        self._komunikat.setWordWrap(True)

        przyciski = QHBoxLayout()
        przyciski.addWidget(self._przycisk_wniosek)
        przyciski.addWidget(self._przycisk_postanowienie)
        przyciski.addWidget(self._przycisk_obnizenie)
        przyciski.addWidget(self._przycisk_usun_obnizenie)
        przyciski.addWidget(self._przycisk_usun_wniosek)
        przyciski.addStretch(1)

        uklad = QVBoxLayout(self)
        uklad.addWidget(opis)
        uklad.addWidget(QLabel("Wnioski o przekazanie środków"))
        uklad.addWidget(self._wnioski, 1)
        uklad.addWidget(QLabel("Zapłaty z rachunku VAT przed terminem"))
        uklad.addWidget(self._obnizenia, 1)
        uklad.addLayout(przyciski)
        uklad.addWidget(self._komunikat)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for pole in (
            _POL_LISTA_WNIOSKOW,
            _POL_LISTA_OBNIZEN,
            _POL_WNIOSEK,
            _POL_POSTANOWIENIE,
            _POL_OBNIZENIE,
            _POL_USUN_OBNIZENIE,
        ):
            self._watek.router_bledow.zarejestruj(pole, self._blad)

    @staticmethod
    def _tabela(nazwa: str, kolumny: tuple[str, ...]) -> QTableWidget:
        tabela = QTableWidget(0, len(kolumny))
        tabela.setObjectName(nazwa)
        tabela.setHorizontalHeaderLabels(list(kolumny))
        zastosuj_wyglad_tabeli(tabela)
        tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tabela.verticalHeader().setVisible(False)
        # Każda kolumna ma szerokość treści; nadmiar przewija się w bok, a granicę daje `zastosuj_wyglad_tabeli`.
        tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        return tabela

    # --- odczyt i stan -------------------------------------------------

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        super().showEvent(zdarzenie)
        self.odswiez()

    def odswiez(self) -> None:
        self._czytaj_wnioski()
        self._czytaj_obnizenia()

    def _czytaj_wnioski(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA_WNIOSKOW, polecenia.lista_wnioskow_rachunek_vat, opis="Wnioski o środki z rachunku VAT")

    def _czytaj_obnizenia(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA_OBNIZEN, polecenia.lista_obnizen_zobowiazania_vat, opis="Zapłaty z rachunku VAT")

    def _wyczysc(self) -> None:
        self._wnioski.setRowCount(0)
        self._obnizenia.setRowCount(0)
        self._komunikat.setText("")
        self._zaznaczenie_zmienione()

    def _wypelnij_wnioski(self, wnioski: tuple[WniosekRachunekVat, ...]) -> None:
        self._wnioski.setRowCount(len(wnioski))
        for indeks, wniosek in enumerate(wnioski):
            wartosci = (
                f"nr {wniosek.id}",
                wniosek.rachunek_vat,
                wniosek.rachunek_docelowy,
                str(wniosek.kwota),
                wniosek.data_zlozenia.isoformat(),
                wniosek.termin.isoformat(),
                "bez postanowienia" if wniosek.wynik is None else wniosek.wynik,
                "" if wniosek.kwota_przekazana is None else str(wniosek.kwota_przekazana),
            )
            for kolumna, tekst in enumerate(wartosci):
                pozycja = QTableWidgetItem(tekst)
                if kolumna == 0:
                    # Identyfikator wniosku i stan otwarcia idą do postanowienia; wiersz nie zna ich inaczej.
                    pozycja.setData(Qt.ItemDataRole.UserRole, (wniosek.id, wniosek.wynik is None))
                self._wnioski.setItem(indeks, kolumna, pozycja)
        self._zaznaczenie_zmienione()

    def _wypelnij_obnizenia(self, obnizenia: tuple[ObnizenieVat, ...]) -> None:
        self._obnizenia.setRowCount(len(obnizenia))
        for indeks, o in enumerate(obnizenia):
            wartosci = (
                o.okres if not o.nieaktualne else f"{o.okres} (do przeliczenia: P_51 {o.p_51_niezgodny} zł)",
                str(o.zobowiazanie),
                o.data_zaplaty.isoformat(),
                o.termin.isoformat(),
                str(o.dni),
                str(o.stopa_procent),
                o.zrodlo_stopy,
                str(o.obnizenie),
            )
            for kolumna, tekst in enumerate(wartosci):
                pozycja = QTableWidgetItem(tekst)
                if kolumna == 0:
                    pozycja.setData(Qt.ItemDataRole.UserRole, o.id)
                self._obnizenia.setItem(indeks, kolumna, pozycja)

    def _zaznaczenie(self) -> tuple[int, bool] | None:
        pozycja = self._wnioski.item(self._wnioski.currentRow(), 0)
        if pozycja is None:
            return None
        return cast("tuple[int, bool]", pozycja.data(Qt.ItemDataRole.UserRole))

    def _zaznaczenie_zmienione(self) -> None:
        zaznaczenie = self._zaznaczenie()
        self._przycisk_postanowienie.setEnabled(zaznaczenie is not None and zaznaczenie[1])
        self._przycisk_usun_wniosek.setEnabled(zaznaczenie is not None)

    def _zaznaczone_obnizenie(self) -> int | None:
        pozycja = self._obnizenia.item(self._obnizenia.currentRow(), 0)
        if pozycja is None:
            return None
        return cast("int", pozycja.data(Qt.ItemDataRole.UserRole))

    def _zaznaczenie_obnizenia_zmienione(self) -> None:
        self._przycisk_usun_obnizenie.setEnabled(self._zaznaczone_obnizenie() is not None)

    # --- zapisy ---------------------------------------------------------

    def _dodaj_wniosek(self) -> None:
        dialog = DialogWniosekRachunekVat(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_WNIOSEK,
            polecenia.dodaj_wniosek_rachunek_vat,
            opis="Wniosek o przekazanie środków z rachunku VAT",
            **dialog.wartosci(),
        )

    def _zapisz_postanowienie(self) -> None:
        zaznaczenie = self._zaznaczenie()
        if zaznaczenie is None or not zaznaczenie[1]:
            return
        wniosek_id = zaznaczenie[0]
        pozycja = self._wnioski.item(self._wnioski.currentRow(), 0)
        opis = f"Wniosek nr {wniosek_id}: {pozycja.text() if pozycja else ''}. Podaj datę i wynik postanowienia."
        dialog = DialogPostanowienie(opis, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_POSTANOWIENIE,
            polecenia.zapisz_postanowienie_rachunek_vat,
            wniosek_id,
            opis="Postanowienie o przekazaniu środków z rachunku VAT",
            **dialog.wartosci(),
        )

    def _dodaj_obnizenie(self) -> None:
        dialog = DialogObnizenie(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_OBNIZENIE,
            polecenia.dodaj_obnizenie_zobowiazania_vat,
            opis="Zapłata podatku z rachunku VAT przed terminem",
            **dialog.wartosci(),
        )

    def _usun_obnizenie(self) -> None:
        id_wpisu = self._zaznaczone_obnizenie()
        if id_wpisu is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie wpisu obniżenia",
            f"Usunąć wpis obniżenia nr {id_wpisu}? Plik JPK z P_67 za ten okres trzeba wygenerować ponownie.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_OBNIZENIE,
            polecenia.usun_obnizenie_zobowiazania_vat,
            opis="Usunięcie wpisu obniżenia z rachunku VAT",
            obnizenie_id=id_wpisu,
        )

    def _usun_wniosek(self) -> None:
        zaznaczenie = self._zaznaczenie()
        if zaznaczenie is None:
            return
        wniosek_id = zaznaczenie[0]
        pytanie = QMessageBox(
            QMessageBox.Icon.Question,
            "Usunięcie wniosku",
            f"Usunąć wniosek nr {wniosek_id}? Dawna treść zostaje w dzienniku.",
            QMessageBox.StandardButton.No,
            self,
        )
        tak = pytanie.addButton("Usuń", QMessageBox.ButtonRole.DestructiveRole)
        nie_rachunek_vat = QCheckBox("To nie jest rachunek VAT")
        pytanie.setCheckBox(nie_rachunek_vat)
        pytanie.exec()
        if pytanie.clickedButton() is not tak:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_WNIOSEK,
            polecenia.usun_wniosek_rachunek_vat,
            opis="Usunięcie wniosku o rachunek VAT",
            wniosek_id=wniosek_id,
            potwierdzam_nie_rachunek_vat=nie_rachunek_vat.isChecked(),
        )

    # --- odpowiedzi -----------------------------------------------------

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in (
            _POL_LISTA_WNIOSKOW,
            _POL_LISTA_OBNIZEN,
            _POL_WNIOSEK,
            _POL_POSTANOWIENIE,
            _POL_OBNIZENIE,
            _POL_USUN_OBNIZENIE,
            _POL_USUN_WNIOSEK,
        ):
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA_WNIOSKOW:
            self._wypelnij_wnioski(cast("tuple[WniosekRachunekVat, ...]", wynik))
            return
        if id_polecenia == _POL_LISTA_OBNIZEN:
            self._wypelnij_obnizenia(cast("tuple[ObnizenieVat, ...]", wynik))
            return
        if id_polecenia == _POL_OBNIZENIE:
            obnizenie = cast("WynikObnizenia", wynik)
            komunikat = f"Zapisano zapłatę z rachunku VAT nr {obnizenie.id}. {obnizenie.uwaga}".strip()
        else:
            komunikat = {
                _POL_WNIOSEK: f"Zapisano wniosek nr {wynik}.",
                _POL_POSTANOWIENIE: "Zapisano postanowienie.",
                _POL_USUN_OBNIZENIE: f"Usunięto wpis obniżenia. {wynik}".strip(),
                _POL_USUN_WNIOSEK: "Usunięto wniosek o rachunek VAT.",
            }[str(id_polecenia)]
        self._komunikat.setText(komunikat)
        # Wniosek i postanowienie nie zmieniają obniżeń, a lista obniżeń zbiera pełne JPK na każdy wpis.
        if id_polecenia in (_POL_WNIOSEK, _POL_POSTANOWIENIE):
            self._czytaj_wnioski()
        else:
            self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._komunikat.setText(f"Nie wykonano. {wyjatek}")
        pokaz_blad_domenowy(self, wyjatek)
