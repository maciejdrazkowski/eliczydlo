"""Panel „Kartoteka statusu VAT spółki” na ekranie VAT i JPK.

Tor ksiąg handlowych: u JDG panel jest ukryty i nie wysyła żadnego zlecenia (JDG ma
status VAT w profilu podatkowym). Odczyt i zapis idą przez `klienci.polecenia`, czyli tę
samą usługę co CLI `vat-spolki`. Panel niczego nie wylicza: zdanie o źródle statusu i
wiersze okresów przychodzą z usługi.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.vat_spolki import DaneKartoteki

_MIEJSCE = "vat_spolki"
_POL_DANE = "dane"
_POL_USTAL = "ustal"
_POL_POPRAW = "popraw"
# Pozycja „wybierz” jest pierwsza i pusta: status poprawianego wpisu nie jest wartością startową, bo wtedy
# poprawka po cichu nadałaby okresowi status z listy (np. „Czynny” zamiast „Zwolniony”).
_STATUSY = (
    ("", "wybierz"),
    ("czynny", "Czynny"),
    ("zwolniony", "Zwolniony"),
    ("niezarejestrowany", "Niezarejestrowany"),
)
_ZDANIE_BEZ_STATUSU = "Wybierz status VAT spółki: czynny, zwolniony albo niezarejestrowany. Program nie wybiera go za ciebie."
_CZESTOTLIWOSCI = (
    ("", "Nie dotyczy"),
    ("miesieczna", "Miesięczna"),
    ("kwartalna", "Kwartalna"),
)
_METODY_KASOWE = (
    ("", "Nie dotyczy"),
    ("tak", "Tak"),
    ("nie", "Nie"),
)
_KOLUMNY = ("Obowiązuje od", "Obowiązuje do", "Status VAT", "JPK", "Metoda kasowa")


class PanelKartotekiVatSpolki(QGroupBox):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__("Kartoteka statusu VAT spółki", parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)

        self._zrodlo = QLabel()
        self._zrodlo.setObjectName("vat_spolki_zrodlo")
        self._zrodlo.setWordWrap(True)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setObjectName("vat_spolki_tabela")
        self._tabela.setHorizontalHeaderLabels(list(_KOLUMNY))
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.verticalHeader().setVisible(False)
        self._tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        self._pole_od = QLineEdit(date.today().isoformat())
        self._pole_od.setObjectName("vat_spolki_od")
        self._pole_od.setToolTip("Data, od której obowiązuje status (RRRR-MM-DD).")
        self._wybor = QComboBox()
        self._wybor.setObjectName("vat_spolki_status")
        for wartosc, napis in _STATUSY:
            self._wybor.addItem(napis, wartosc)
        self._wybor_jpk = QComboBox()
        self._wybor_jpk.setObjectName("vat_spolki_jpk")
        for wartosc, napis in _CZESTOTLIWOSCI:
            self._wybor_jpk.addItem(napis, wartosc)
        self._wybor_metody = QComboBox()
        self._wybor_metody.setObjectName("vat_spolki_metoda")
        for wartosc, napis in _METODY_KASOWE:
            self._wybor_metody.addItem(napis, wartosc)
        self._pole_podstawa = QLineEdit()
        self._pole_podstawa.setObjectName("vat_spolki_podstawa")
        self._pole_podstawa.setPlaceholderText("skąd wiadomo, np. zgłoszenie VAT-R albo zwolnienie z art. 113")
        self._pole_powod = QLineEdit()
        self._pole_powod.setObjectName("vat_spolki_powod")
        self._pole_powod.setPlaceholderText("powód korekty (wymagany przy poprawie wpisu)")
        self._pole_nowy_od = QLineEdit()
        self._pole_nowy_od.setObjectName("vat_spolki_nowy_od")
        self._pole_nowy_od.setPlaceholderText("nowy początek RRRR-MM-DD, pusto = bez zmiany daty")
        self._przycisk = QPushButton("Zapisz kartotekę statusu VAT")
        self._przycisk.setObjectName("vat_spolki_zapisz")
        self._przycisk_popraw = QPushButton("Popraw wpis od tej daty")
        self._przycisk_popraw.setObjectName("vat_spolki_popraw")
        self._wynik = QLabel()
        self._wynik.setObjectName("vat_spolki_wynik")
        self._wynik.setWordWrap(True)

        # Trzy rzędy: w jednym minimum wiersza (pola i dwa przyciski z pełnymi napisami) przekraczało
        # stos ekranu VAT i JPK (928 px), a ekran dostawał poziome przewijanie.
        formularz = QHBoxLayout()
        formularz.addWidget(QLabel("Od (RRRR-MM-DD):"))
        formularz.addWidget(self._pole_od)
        formularz.addWidget(self._wybor)
        formularz.addWidget(self._przycisk)

        formularz_jpk = QHBoxLayout()
        formularz_jpk.addWidget(QLabel("JPK:"))
        formularz_jpk.addWidget(self._wybor_jpk)
        formularz_jpk.addWidget(QLabel("Metoda kasowa:"))
        formularz_jpk.addWidget(self._wybor_metody)
        formularz_jpk.addStretch(1)

        formularz_powodu = QHBoxLayout()
        formularz_powodu.addWidget(self._pole_podstawa, 1)
        formularz_powodu.addWidget(self._pole_nowy_od, 1)
        formularz_powodu.addWidget(self._pole_powod, 1)
        formularz_powodu.addWidget(self._przycisk_popraw)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._zrodlo)
        uklad.addWidget(self._tabela)
        uklad.addLayout(formularz)
        uklad.addLayout(formularz_jpk)
        uklad.addLayout(formularz_powodu)
        uklad.addWidget(self._wynik)

        self._przycisk.clicked.connect(self._zapisz)
        self._przycisk_popraw.clicked.connect(self._popraw)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for pole in (_POL_DANE, _POL_USTAL, _POL_POPRAW):
            self._watek.router_bledow.zarejestruj(self._id(pole), self._blad)
        self.odswiez()

    def odswiez(self) -> None:
        """U JDG panel znika i nie czyta niczego; u spółki czyta kartotekę na wątku bazy."""
        spolka = prowadzi_ksiegi_handlowe(self._cfg)
        self.setVisible(spolka)
        if spolka:
            self._kontekst.wyslij(
                self._watek,
                self._id(_POL_DANE),
                polecenia.pobierz_kartoteke_vat_spolki,
                opis="Kartoteka statusu VAT spółki",
            )

    def _podmiot_zmieniony(self, _entity_id: str) -> None:
        self._wyczysc_pola_wpisu()
        # Data od wraca do wartości startowej z konstruktora, a nie zostaje z wpisu poprzedniej firmy.
        self._pole_od.setText(date.today().isoformat())
        self.odswiez()

    def _wyczysc_pola_wpisu(self) -> None:
        """Status, JPK, metoda kasowa, podstawa, powód i nowy początek wracają do pustych po zapisie i po zmianie podmiotu,
        żeby poprawka z poprzedniego wpisu nie trafiła do następnego."""
        self._wybor.setCurrentIndex(0)
        self._wybor_jpk.setCurrentIndex(0)
        self._wybor_metody.setCurrentIndex(0)
        self._pole_podstawa.clear()
        self._pole_powod.clear()
        self._pole_nowy_od.clear()

    def _zapisz(self) -> None:
        if not self._wybrany_status():
            self._wynik.setText(_ZDANIE_BEZ_STATUSU)
            return
        self._zablokuj_przyciski()
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_USTAL),
            polecenia.ustal_kartoteke_vat_spolki,
            obowiazuje_od_tekst=self._pole_od.text(),
            status_vat=self._wybrany_status(),
            podstawa=self._pole_podstawa.text(),
            czestotliwosc_jpk=self._czestotliwosc_z_okna(),
            metoda_kasowa=self._metoda_z_okna(),
            opis="Zapis kartoteki statusu VAT spółki",
        )

    def _wybrany_status(self) -> str:
        return str(self._wybor.currentData() or "")

    def _popraw(self) -> None:
        if not self._wybrany_status():
            self._wynik.setText(_ZDANIE_BEZ_STATUSU)
            return
        self._zablokuj_przyciski()
        self._kontekst.wyslij(
            self._watek,
            self._id(_POL_POPRAW),
            polecenia.popraw_kartoteke_vat_spolki,
            obowiazuje_od_tekst=self._pole_od.text(),
            status_vat=self._wybrany_status(),
            podstawa=self._pole_podstawa.text(),
            czestotliwosc_jpk=self._czestotliwosc_z_okna(),
            metoda_kasowa=self._metoda_z_okna(),
            powod=self._pole_powod.text(),
            nowy_od_tekst=self._pole_nowy_od.text(),
            opis="Poprawa wpisu kartoteki statusu VAT spółki",
        )

    def _czestotliwosc_z_okna(self) -> str | None:
        """Wybór z listy jako odpowiedź: pusta pozycja to brak odpowiedzi, a nie domyślna wartość."""
        wartosc = str(self._wybor_jpk.currentData())
        return wartosc or None

    def _metoda_z_okna(self) -> bool | None:
        """„Tak”/„Nie” jako odpowiedź; pusta pozycja to brak odpowiedzi (`None`), nie „nie”."""
        wartosc = str(self._wybor_metody.currentData())
        return None if not wartosc else wartosc == "tak"

    def _zablokuj_przyciski(self) -> None:
        self._przycisk.setEnabled(False)
        self._przycisk_popraw.setEnabled(False)

    def _odblokuj_przyciski(self) -> None:
        self._przycisk.setEnabled(True)
        self._przycisk_popraw.setEnabled(True)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        pole = self._pole(id_polecenia)
        if pole is None or not self._kontekst.przyjmij(id_polecenia):
            return
        if pole == _POL_DANE:
            assert isinstance(wynik, DaneKartoteki)
            self._pokaz(wynik)
        else:
            self._odblokuj_przyciski()
            self._wynik.setText(
                f"Zapisano kartotekę statusu VAT spółki nr {wynik}."
                if pole == _POL_USTAL
                else f"Poprawiono wpis kartoteki statusu VAT spółki nr {wynik}. Zmiana jest w dzienniku."
            )
            self._wyczysc_pola_wpisu()
            self.odswiez()

    def _pokaz(self, dane: DaneKartoteki) -> None:
        self._zrodlo.setText(dane.zrodlo)
        self._tabela.setRowCount(len(dane.wiersze))
        for wiersz, komorki in enumerate(dane.wiersze):
            for kolumna, tekst in enumerate(komorki):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        pole = self._pole(id_polecenia)
        if pole is None or not self._kontekst.przyjmij(id_polecenia):
            return
        if pole == _POL_DANE:
            self._zrodlo.setText(f"Kartoteka statusu VAT spółki nie wczytana. {wyjatek}")
        else:
            self._odblokuj_przyciski()
            self._wynik.setText(f"Kartoteka nie zapisana. {wyjatek}")

    def _id(self, pole: str) -> tuple[str, str]:
        """Identyfikator zlecenia tego panelu; router przyjmuje jednego właściciela na `id`."""
        return (_MIEJSCE, pole)

    def _pole(self, id_polecenia: object) -> str | None:
        """Pole zlecenia tego panelu albo None, gdy zlecenie jest z innego miejsca."""
        if isinstance(id_polecenia, tuple) and len(id_polecenia) == 2 and id_polecenia[0] == _MIEJSCE:
            return str(id_polecenia[1])
        return None
