"""Ekran „VAT-UE” — informacja podsumowująca i korekta VAT-UEK za miesiąc.

Ekran niczego nie liczy: stan, generowanie pliku, odnotowanie złożenia i flaga
pośrednika idą przez `polecenia.*_vat_ue` (ta sama funkcja co CLI `vat-ue` i
strona „/vat-ue”). Każde wywołanie biegnie w wątku bazy (`WatekBazy`), a wynik
wraca sygnałem. Program niczego nie wysyła do urzędu.
"""

from __future__ import annotations

from typing import cast

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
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
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.vat_ue import WpisInformacji, WynikInformacji

_POL_STAN = "vat_ue_stan"
_POL_GENERUJ = "vat_ue_generuj"
_POL_ODNOTUJ = "vat_ue_odnotuj"
_POL_POSREDNIK = "vat_ue_posrednik"

RODZAJE = ("VAT-UE", "VAT-UEK")
_KOLUMNY_WPISOW = ("Rodzaj", "SHA-256", "Złożono")
_INDEKS_RODZAJ, _INDEKS_SHA, _INDEKS_ZLOZONO = range(3)


def _kontener(uklad: QHBoxLayout) -> QWidget:
    """Pasek poziomy jako widget, bo karta przyjmuje widgety, nie układy."""
    kontener = QWidget()
    kontener.setLayout(uklad)
    return kontener


class EkranVatUe(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)

        self._naglowek = naglowek_ekranu("VAT-UE")

        # --- okres i stan ---
        self._okres = QLineEdit()
        self._okres.setPlaceholderText("RRRR-MM")
        self._przycisk_stan = QPushButton("Pokaż stan")
        self._przycisk_stan.clicked.connect(self.pokaz_stan)
        pasek = QHBoxLayout()
        pasek.addWidget(QLabel("Miesiąc"))
        pasek.addWidget(self._okres)
        pasek.addWidget(self._przycisk_stan)
        pasek.addStretch()

        self._tabela = QTableWidget(0, len(_KOLUMNY_WPISOW))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY_WPISOW)
        self._tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela.verticalHeader().setVisible(False)
        self._tabela.horizontalHeader().setSectionResizeMode(_INDEKS_SHA, QHeaderView.ResizeMode.Stretch)
        zastosuj_wyglad_tabeli(self._tabela)
        self._karta_stan = Karta("Informacje za wybrany miesiąc")
        self._karta_stan.dodaj(_kontener(pasek))
        self._karta_stan.dodaj(self._tabela, 1)

        # --- generowanie ---
        self._rodzaj = QComboBox()
        self._rodzaj.addItems(list(RODZAJE))
        self._przycisk_generuj = QPushButton("Wygeneruj i sprawdź XSD")
        self._przycisk_generuj.clicked.connect(self.generuj)
        pasek_generuj = QHBoxLayout()
        pasek_generuj.addWidget(QLabel("Rodzaj"))
        pasek_generuj.addWidget(self._rodzaj)
        pasek_generuj.addWidget(self._przycisk_generuj)
        pasek_generuj.addStretch()
        self._karta_generuj = Karta("Generowanie pliku")
        self._karta_generuj.dodaj(QLabel(
            "Plik XML powstaje po walidacji XSD. Program niczego nie wysyła: "
            "składa się go w e-formularzu MF albo w e-Urzędzie Skarbowym."
        ))
        self._karta_generuj.dodaj(_kontener(pasek_generuj))

        # --- odnotowanie złożenia ---
        self._sha = QLineEdit()
        self._sha.setPlaceholderText("SHA-256 z wydruku kontrolnego")
        self._zlozono = QLineEdit()
        self._zlozono.setPlaceholderText("RRRR-MM-DD")
        self._identyfikator = QLineEdit()
        self._identyfikator.setPlaceholderText("identyfikator z UPO (nieobowiązkowy)")
        self._przycisk_odnotuj = QPushButton("Odnotuj złożenie")
        self._przycisk_odnotuj.clicked.connect(self.odnotuj)
        pasek_odnotuj = QHBoxLayout()
        for etykieta, pole in (("SHA-256", self._sha), ("Złożono", self._zlozono), ("Id", self._identyfikator)):
            pasek_odnotuj.addWidget(QLabel(etykieta))
            pasek_odnotuj.addWidget(pole)
        pasek_odnotuj.addWidget(self._przycisk_odnotuj)
        self._karta_odnotuj = Karta("Odnotowanie złożenia")
        self._karta_odnotuj.dodaj(_kontener(pasek_odnotuj))

        # --- pośrednik ---
        self._faktura_id = QLineEdit()
        self._faktura_id.setPlaceholderText("id faktury sprzedaży")
        self._posrednik = QCheckBox("pośrednik w trójstronnej procedurze (P_Dd=2)")
        self._przycisk_posrednik = QPushButton("Zapisz flagę")
        self._przycisk_posrednik.clicked.connect(self.ustaw_posrednika)
        pasek_posrednik = QHBoxLayout()
        pasek_posrednik.addWidget(QLabel("Faktura"))
        pasek_posrednik.addWidget(self._faktura_id)
        pasek_posrednik.addWidget(self._posrednik)
        pasek_posrednik.addWidget(self._przycisk_posrednik)
        self._karta_posrednik = Karta("Pośrednik na WDT")
        self._karta_posrednik.dodaj(_kontener(pasek_posrednik))

        # --- wynik ---
        self._wynik = QPlainTextEdit()
        self._wynik.setReadOnly(True)
        self._wynik.setPlaceholderText("Tu pojawi się wydruk kontrolny albo komunikat o odmowie.")
        self._karta_wynik = Karta("Wynik")
        self._karta_wynik.dodaj(self._wynik, 1)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._karta_stan, 1)
        uklad.addWidget(self._karta_generuj)
        uklad.addWidget(self._karta_odnotuj)
        uklad.addWidget(self._karta_posrednik)
        uklad.addWidget(self._karta_wynik, 1)

        self._zajetosc = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for pol in (_POL_STAN, _POL_GENERUJ, _POL_ODNOTUJ, _POL_POSREDNIK):
            router.zarejestruj(pol, self._blad)

    # --- zlecenia ---

    def pokaz_stan(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_informacje_vat_ue, self._okres.text().strip())

    def generuj(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_GENERUJ,
            polecenia.zapisz_vat_ue,
            self._okres.text().strip(),
            self._rodzaj.currentText(),
            opis="Generowanie VAT-UE",
        )

    def odnotuj(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODNOTUJ,
            polecenia.odnotuj_zlozenie_vat_ue,
            self._okres.text().strip(),
            self._sha.text().strip(),
            self._zlozono.text().strip(),
            identyfikator=self._identyfikator.text().strip() or None,
            opis="Odnotowanie złożenia",
        )

    def ustaw_posrednika(self) -> None:
        tekst = self._faktura_id.text().strip()
        if not tekst.isdigit():
            self._wynik.setPlainText("Podaj numer id faktury sprzedaży (liczbę) przed zmianą flagi pośrednika.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POSREDNIK,
            polecenia.ustaw_posrednika_vat_ue,
            int(tekst),
            self._posrednik.isChecked(),
            opis="Flaga pośrednika",
        )

    # --- wyniki ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_STAN:
            self._pokaz_stan(cast(tuple[WpisInformacji, ...], wynik))
        elif id_polecenia == _POL_GENERUJ:
            self._wynik.setPlainText(polecenia.wydruk_kontrolny_vat_ue(cast(WynikInformacji, wynik)))
            self._odswiez_stan()
        elif id_polecenia == _POL_ODNOTUJ:
            self._wynik.setPlainText(f"Odnotowano złożenie (wpis {wynik}).")
            self._odswiez_stan()
        elif id_polecenia == _POL_POSREDNIK:
            self._wynik.setPlainText("Flaga pośrednika zapisana.")

    def _pokaz_stan(self, wpisy: tuple[WpisInformacji, ...]) -> None:
        self._tabela.setRowCount(len(wpisy))
        for wiersz, w in enumerate(wpisy):
            self._tabela.setItem(wiersz, _INDEKS_RODZAJ, QTableWidgetItem(w.rodzaj))
            self._tabela.setItem(wiersz, _INDEKS_SHA, QTableWidgetItem(w.sha256))
            self._tabela.setItem(wiersz, _INDEKS_ZLOZONO, QTableWidgetItem("tak" if w.zlozono else "NIE"))
        if not wpisy:
            self._wynik.setPlainText("Za ten miesiąc nie wygenerowano jeszcze informacji VAT-UE ani VAT-UEK.")

    def _odswiez_stan(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_STAN, polecenia.pobierz_informacje_vat_ue, self._okres.text().strip())

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        self._wynik.setPlainText(str(wyjatek))
        pokaz_blad_domenowy(self, wyjatek)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._tabela.setRowCount(0)
        self._wynik.setPlainText("")

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_stan.setEnabled(not zajety)
        self._przycisk_generuj.setEnabled(not zajety)
        self._przycisk_odnotuj.setEnabled(not zajety)
        self._przycisk_posrednik.setEnabled(not zajety)
        if zajety:
            self._zajetosc.pokaz("Przetwarzanie…")
        else:
            self._zajetosc.ukryj()
