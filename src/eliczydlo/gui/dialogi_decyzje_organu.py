"""Decyzje organu o ratach (art. 67a § 1 OP, art. 29 ust. 1 SUS) z ekranu Skrzynka pracy.

Dialog pokazuje raty takie, jak wpisano je z dokumentu, i stan każdej raty. Dodanie, wpłatę raty
i usunięcie wykonuje ta sama funkcja co CLI `podatki decyzja` i strona: `klienci.polecenia`.
Pola formularzy startują puste, bez wartości domyślnych: program nie zgaduje zobowiązania,
terminu ani kwoty. Odmowa usługi idzie pod komunikat i do okna błędu."""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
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
from eliczydlo.uslugi.decyzje_organu import NAZWY_ZOBOWIAZAN, PODSTAWY, DecyzjaOrganu

_POL_LISTA = "decyzje_organu_lista"
_POL_DODAJ = "decyzje_organu_dodaj"
_POL_USUN = "decyzje_organu_usun"
_POL_ZAPLAC = "decyzje_organu_zaplac"

_KOLUMNY = ("Decyzja", "Zobowiązanie", "Okres", "Podstawa", "Rata", "Termin", "Kwota", "Zapłacono", "Pozostało")

_OPIS_EKRANU = (
    "Decyzja organu rozkłada zobowiązanie na raty (art. 67a § 1 pkt 1 i 2 OP), a umowa o ratach ze składek "
    "jest z art. 29 ust. 1 SUS. Raty są takie, jak w dokumencie. Niezapłacona rata po terminie wraca do "
    "Skrzynki jako zaległość."
)


def _tekst_lub_brak(tekst: str) -> str | None:
    """Pole puste to brak wartości, a nie napis pusty."""
    return tekst.strip() or None


class DialogDodajDecyzje(QDialog):
    """Formularz decyzji albo umowy z ratami. Każde pole startuje puste."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj decyzję organu o ratach")
        self.setMinimumWidth(520)

        self._zobowiazanie = QComboBox()
        self._zobowiazanie.setObjectName("decyzja_zobowiazanie")
        self._zobowiazanie.addItem("wybierz zobowiązanie", "")
        for klucz, nazwa in NAZWY_ZOBOWIAZAN.items():
            self._zobowiazanie.addItem(nazwa, klucz)
        self._zobowiazanie.setCurrentIndex(0)

        self._okres = QLineEdit()
        self._okres.setObjectName("decyzja_okres")
        self._okres.setPlaceholderText("RRRR-MM, a dla dopłaty z zeznania RRRR")

        self._rodzaj = QComboBox()
        self._rodzaj.setObjectName("decyzja_rodzaj")
        self._rodzaj.addItem("wybierz rodzaj", "")
        for klucz, podstawa in PODSTAWY.items():
            self._rodzaj.addItem(f"{klucz} ({podstawa})", klucz)
        self._rodzaj.setCurrentIndex(0)

        self._data_decyzji = QLineEdit()
        self._data_decyzji.setObjectName("decyzja_data")
        self._data_decyzji.setPlaceholderText("RRRR-MM-DD")

        self._doreczono = QLineEdit()
        self._doreczono.setObjectName("decyzja_doreczono")
        self._doreczono.setPlaceholderText("RRRR-MM-DD, puste bez daty doręczenia")

        self._kwota = QLineEdit()
        self._kwota.setObjectName("decyzja_kwota")
        self._kwota.setPlaceholderText("kwota z dokumentu, w zł")

        self._raty = QPlainTextEdit()
        self._raty.setObjectName("decyzja_raty")
        self._raty.setPlaceholderText("jedna rata w wierszu: RRRR-MM-DD:kwota")

        self._oplata = QLineEdit()
        self._oplata.setObjectName("decyzja_oplata")
        self._oplata.setPlaceholderText("opłata prolongacyjna z dokumentu, jeśli jest")

        self._uwagi = QLineEdit()
        self._uwagi.setObjectName("decyzja_uwagi")

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        for etykieta, pole in (
            ("Zobowiązanie:", self._zobowiazanie),
            ("Okres:", self._okres),
            ("Rodzaj ulgi:", self._rodzaj),
            ("Data decyzji:", self._data_decyzji),
            ("Doręczono:", self._doreczono),
            ("Kwota z dokumentu:", self._kwota),
            ("Raty z dokumentu:", self._raty),
            ("Opłata prolongacyjna:", self._oplata),
            ("Uwagi:", self._uwagi),
        ):
            wiersz = QHBoxLayout()
            wiersz.addWidget(QLabel(etykieta))
            wiersz.addWidget(pole, 1)
            uklad.addLayout(wiersz)
        uklad.addWidget(przyciski)

    def wartosci(self) -> dict[str, object]:
        """Pola pod nazwami parametrów `polecenia.dodaj_decyzje_organu` (bez `cfg`, `conn`, `kontekst`)."""
        raty = [wiersz.strip() for wiersz in self._raty.toPlainText().splitlines() if wiersz.strip()]
        return {
            "zobowiazanie": str(self._zobowiazanie.currentData()),
            "okres": self._okres.text().strip(),
            "rodzaj": str(self._rodzaj.currentData()),
            "data_decyzji": self._data_decyzji.text().strip(),
            "doreczono": _tekst_lub_brak(self._doreczono.text()),
            "kwota": self._kwota.text().strip(),
            "raty": raty,
            "oplata_prolongacyjna": _tekst_lub_brak(self._oplata.text()),
            "uwagi": _tekst_lub_brak(self._uwagi.text()),
        }


class DialogZaplacRate(QDialog):
    """Wpłata jednej raty: data i kwota wpisane przez właściciela, bez wartości domyślnych."""

    def __init__(self, opis_raty: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wpłata raty decyzji organu")
        self.setMinimumWidth(420)

        self._data = QLineEdit()
        self._data.setObjectName("decyzja_wplata_data")
        self._data.setPlaceholderText("RRRR-MM-DD, dzień obciążenia rachunku")
        self._kwota = QLineEdit()
        self._kwota.setObjectName("decyzja_wplata_kwota")
        self._kwota.setPlaceholderText("kwota wpłaty w zł")

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(QLabel(opis_raty))
        for etykieta, pole in (("Data wpłaty:", self._data), ("Kwota:", self._kwota)):
            wiersz = QHBoxLayout()
            wiersz.addWidget(QLabel(etykieta))
            wiersz.addWidget(pole, 1)
            uklad.addLayout(wiersz)
        uklad.addWidget(przyciski)

    def wartosci(self) -> dict[str, object]:
        """Pola pod nazwami parametrów `polecenia.zaplac_rate_decyzji` (bez `decyzja_id`, `rata_nr`, `cfg`, `conn`, `kontekst`)."""
        return {"data_wplaty": self._data.text().strip(), "kwota": self._kwota.text().strip()}


class DialogDecyzjeOrganu(QDialog):
    """Lista decyzji i ich rat z przyciskami dodania, wpłaty i usunięcia."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Decyzje organu o ratach")
        self.setMinimumSize(900, 420)
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self._wyczysc())

        opis = QLabel(_OPIS_EKRANU)
        opis.setWordWrap(True)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setObjectName("decyzje_organu_tabela")
        self._tabela.setHorizontalHeaderLabels(list(_KOLUMNY))
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.verticalHeader().setVisible(False)
        # Każda kolumna ma szerokość treści; nadmiar przewija się w bok, a granicę daje `zastosuj_wyglad_tabeli`.
        self._tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.itemSelectionChanged.connect(self._zaznaczenie_zmienione)

        self._przycisk_dodaj = QPushButton("Dodaj decyzję…")
        self._przycisk_dodaj.setObjectName("decyzja_przycisk_dodaj")
        self._przycisk_zaplac = QPushButton("Zapłać ratę…")
        self._przycisk_zaplac.setObjectName("decyzja_przycisk_zaplac")
        self._przycisk_zaplac.setEnabled(False)
        self._przycisk_usun = QPushButton("Usuń decyzję")
        self._przycisk_usun.setObjectName("decyzja_przycisk_usun")
        self._przycisk_usun.setEnabled(False)
        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_zaplac.clicked.connect(self._zaplac)
        self._przycisk_usun.clicked.connect(self._usun)

        self._komunikat = QLabel("")
        self._komunikat.setObjectName("decyzja_komunikat")
        self._komunikat.setWordWrap(True)

        przyciski = QHBoxLayout()
        przyciski.addWidget(self._przycisk_dodaj)
        przyciski.addWidget(self._przycisk_zaplac)
        przyciski.addWidget(self._przycisk_usun)
        przyciski.addStretch(1)

        uklad = QVBoxLayout(self)
        uklad.addWidget(opis)
        uklad.addWidget(self._tabela, 1)
        uklad.addLayout(przyciski)
        uklad.addWidget(self._komunikat)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for pole in (_POL_LISTA, _POL_DODAJ, _POL_USUN, _POL_ZAPLAC):
            self._watek.router_bledow.zarejestruj(pole, self._blad)

    # --- odczyt i stan -------------------------------------------------

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        super().showEvent(zdarzenie)
        self.odswiez()

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.lista_decyzji_organu, opis="Decyzje organu")

    def _wyczysc(self) -> None:
        self._tabela.setRowCount(0)
        self._komunikat.setText("")
        self._zaznaczenie_zmienione()

    def _wypelnij(self, decyzje: tuple[DecyzjaOrganu, ...]) -> None:
        wiersze = [(d, rata) for d in decyzje for rata in d.raty]
        self._tabela.setRowCount(len(wiersze))
        for indeks, (decyzja, rata) in enumerate(wiersze):
            wartosci = (
                f"nr {decyzja.id}",
                NAZWY_ZOBOWIAZAN[decyzja.zobowiazanie],
                decyzja.okres,
                decyzja.podstawa,
                str(rata.nr),
                rata.termin.isoformat(),
                str(rata.kwota),
                str(rata.zaplacono),
                str(rata.pozostalo),
            )
            for kolumna, tekst in enumerate(wartosci):
                pozycja = QTableWidgetItem(tekst)
                if kolumna == 0:
                    # Identyfikatory decyzji i raty idą do wpłaty i usunięcia; wiersz nie zna ich inaczej.
                    pozycja.setData(Qt.ItemDataRole.UserRole, (decyzja.id, rata.nr))
                self._tabela.setItem(indeks, kolumna, pozycja)
        self._zaznaczenie_zmienione()

    def _zaznaczenie(self) -> tuple[int, int] | None:
        pozycja = self._tabela.item(self._tabela.currentRow(), 0)
        if pozycja is None:
            return None
        return pozycja.data(Qt.ItemDataRole.UserRole)

    def _zaznaczenie_zmienione(self) -> None:
        zaznaczono = self._zaznaczenie() is not None
        self._przycisk_zaplac.setEnabled(zaznaczono)
        self._przycisk_usun.setEnabled(zaznaczono)

    # --- zapisy ---------------------------------------------------------

    def _dodaj(self) -> None:
        dialog = DialogDodajDecyzje(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.dodaj_decyzje_organu,
            opis="Dodanie decyzji organu o ratach",
            **dialog.wartosci(),
        )

    def _zaplac(self) -> None:
        zaznaczenie = self._zaznaczenie()
        if zaznaczenie is None:
            return
        decyzja_id, rata_nr = zaznaczenie
        pozostalo = self._tabela.item(self._tabela.currentRow(), 8)
        if pozostalo is None:
            return
        opis = (
            f"Decyzja nr {decyzja_id}, rata nr {rata_nr}: pozostało "
            f"{pozostalo.text()} zł. Podaj datę i kwotę wpłaty."
        )
        dialog = DialogZaplacRate(opis, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPLAC,
            polecenia.zaplac_rate_decyzji,
            decyzja_id,
            rata_nr,
            opis="Wpłata raty decyzji organu",
            **dialog.wartosci(),
        )

    def _usun(self) -> None:
        zaznaczenie = self._zaznaczenie()
        if zaznaczenie is None:
            return
        decyzja_id, _rata_nr = zaznaczenie
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć decyzję?",
            f"Decyzja nr {decyzja_id} zniknie wraz ze wszystkimi ratami i wpłatami. Stan z ratami "
            "zostanie zapisany w dzienniku zdarzeń.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN,
            polecenia.usun_decyzje_organu,
            decyzja_id,
            opis=f"Usunięcie decyzji organu nr {decyzja_id}",
        )

    # --- odpowiedzi -----------------------------------------------------

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in (_POL_LISTA, _POL_DODAJ, _POL_USUN, _POL_ZAPLAC):
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._wypelnij(cast("tuple[DecyzjaOrganu, ...]", wynik))
            return
        komunikat = {
            _POL_DODAJ: f"Zapisano decyzję nr {wynik}.",
            _POL_USUN: "Usunięto decyzję.",
            _POL_ZAPLAC: "Zapisano wpłatę raty.",
        }[str(id_polecenia)]
        self._komunikat.setText(komunikat)
        self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._komunikat.setText(f"Nie wykonano. {wyjatek}")
        pokaz_blad_domenowy(self, wyjatek)
