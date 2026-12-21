"""Dialogi faktur VAT RR (art. 116 ustawy o VAT): rolnik, wystawienie i zapłata.

Dialogi tylko zbierają tekst z formularza. Walidacja, zapis i księgowanie są w
`uslugi.vat_rr`, wołanej przez `klienci.polecenia` (ta sama droga co CLI i strona)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.uslugi.vat_rr import WierszRolnika, etykieta_rolnika


class RolnikRRDialog(QDialog):
    """Dane rolnika ryczałtowego do faktury VAT RR: PESEL albo NIP, rachunek, oświadczenie."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rolnik ryczałtowy (faktura VAT RR)")
        self._nazwa = QLineEdit()
        self._adres = QLineEdit()
        self._pesel = QLineEdit()
        self._nip = QLineEdit()
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("26 cyfr NRB; bez niego zwrot nie wchodzi do odliczenia")
        self._data_oswiadczenia = PoleDatyBezWartosciPoczatkowej()
        self._wskazany_w_ksef = QCheckBox("Rolnik wskazał nabywcę w KSeF (wtedy faktura idzie przez KSeF)")
        formularz = QFormLayout()
        formularz.addRow("Imię i nazwisko / nazwa:", self._nazwa)
        formularz.addRow("Adres:", self._adres)
        formularz.addRow("PESEL:", self._pesel)
        formularz.addRow("NIP (zamiast PESEL):", self._nip)
        formularz.addRow("Rachunek NRB rolnika:", self._rachunek)
        formularz.addRow("Data oświadczenia rolnika:", self._data_oswiadczenia)
        formularz.addRow("", self._wskazany_w_ksef)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.dodaj_rolnika_rr` bez kontekstu. Data oświadczenia
        musi być wybrana; bez niej usługa nie ma daty, więc dialog jej nie zgaduje."""
        data = self._data_oswiadczenia.wartosc
        return {
            "nazwa": self._nazwa.text(),
            "adres": self._adres.text(),
            "pesel": self._pesel.text() or None,
            "nip": self._nip.text() or None,
            "rachunek": self._rachunek.text() or None,
            "data_oswiadczenia": data,
            "wskazany_w_ksef": self._wskazany_w_ksef.isChecked(),
        }


class WystawRRDialog(QDialog):
    """Wystawienie faktury VAT RR poza KSeF: rolnik z listy, dzień nabycia, produkt, ilość i cena netto.
    Dopóki użytkownik nie wybierze rolnika z listy (także gdy lista jest pusta), OK jest wyłączone:
    program nie wybiera rolnika za użytkownika."""

    def __init__(self, rolnicy: Sequence[WierszRolnika], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Wystaw fakturę VAT RR")
        self._rolnik = QComboBox()
        for rolnik in rolnicy:
            self._rolnik.addItem(etykieta_rolnika(rolnik), rolnik.id)
        # Bez domyślnego wyboru: QComboBox sam wybrałby pozycję 0, a program nie zgaduje dostawcy.
        self._rolnik.setCurrentIndex(-1)
        self._data_nabycia = PoleDatyBezWartosciPoczatkowej()
        self._data_wystawienia = PoleDatyBezWartosciPoczatkowej()
        self._produkt = QLineEdit()
        self._jednostka = QLineEdit("t")
        self._ilosc = QLineEdit()
        self._cena = QLineEdit()
        self._zwiazane = QCheckBox("Nabycie związane z dostawą opodatkowaną (art. 116 ust. 6 pkt 1)")
        self._zwiazane.setChecked(True)
        formularz = QFormLayout()
        formularz.addRow("Rolnik:", self._rolnik)
        formularz.addRow("Dzień nabycia:", self._data_nabycia)
        formularz.addRow("Data wystawienia (najpóźniej 7. dnia):", self._data_wystawienia)
        formularz.addRow("Produkt rolny:", self._produkt)
        formularz.addRow("Jednostka miary:", self._jednostka)
        formularz.addRow("Ilość:", self._ilosc)
        formularz.addRow("Cena jednostkowa netto (bez zwrotu):", self._cena)
        formularz.addRow("", self._zwiazane)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        # OK dopiero po wyborze rolnika z listy (pusta lista też zostaje wyłączona).
        self._ok.setEnabled(False)
        self._rolnik.currentIndexChanged.connect(lambda indeks: self._ok.setEnabled(indeks >= 0))
        uklad = QVBoxLayout(self)
        if not rolnicy:
            uklad.addWidget(QLabel("Brak rolników ryczałtowych. Najpierw dodaj rolnika przyciskiem „Rolnik VAT RR”."))
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.wystaw_fakture_rr` bez kontekstu. Daty są
        obowiązkowe: brak wyboru to brak daty, a program jej nie zgaduje."""
        return {
            "rolnik_id": int(self._rolnik.currentData()),
            "data_nabycia": self._data_nabycia.wartosc,
            "data_wystawienia": self._data_wystawienia.wartosc,
            "produkt": self._produkt.text(),
            "jednostka": self._jednostka.text(),
            "ilosc": self._ilosc.text(),
            "cena": self._cena.text(),
            "zwiazane_z_dostawa": self._zwiazane.isChecked(),
        }


class ZaplataRRDialog(QDialog):
    """Zapłata faktury VAT RR: numer faktury, dzień, forma, rachunek i tytuł przelewu z numerem i datą faktury."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zapłata faktury VAT RR")
        self._faktura_id = QSpinBox()
        self._faktura_id.setMinimum(1)
        self._faktura_id.setMaximum(2_147_483_647)
        self._data_zaplaty = PoleDatyBezWartosciPoczatkowej()
        self._forma = QComboBox()
        self._forma.addItem("przelew na rachunek rolnika", "przelew")
        self._forma.addItem("gotówka", "gotowka")
        self._rachunek = QLineEdit()
        self._rachunek.setPlaceholderText("26 cyfr NRB, tylko przy przelewie")
        self._tytul = QLineEdit()
        self._tytul.setPlaceholderText("numer i data faktury RR, np. Zapłata faktury VAT RR/2026/0001 z 20.12.2026")
        self._ostrzezenie = QLabel(
            "Gotówka nie spełnia art. 116 ust. 6 pkt 2: zwrot nie wejdzie do odliczenia, a zwrot pójdzie w koszt KPiR "
            "w miesiącu wystawienia. Przelew bez tytułu z numerem i datą faktury (pkt 3) też nie daje odliczenia."
        )
        formularz = QFormLayout()
        formularz.addRow("Numer faktury RR (id z listy):", self._faktura_id)
        formularz.addRow("Dzień zapłaty:", self._data_zaplaty)
        formularz.addRow("Forma zapłaty:", self._forma)
        formularz.addRow("Rachunek, na który zapłacono:", self._rachunek)
        formularz.addRow("Tytuł przelewu (numer i data faktury RR):", self._tytul)
        formularz.addRow("", self._ostrzezenie)
        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def parametry(self) -> dict[str, object]:
        """Argumenty `klienci.polecenia.zaplac_fakture_rr` bez kontekstu."""
        forma = str(self._forma.currentData())
        return {
            "faktura_rr_id": self._faktura_id.value(),
            "data_zaplaty": self._data_zaplaty.wartosc,
            "forma": forma,
            "rachunek": self._rachunek.text() or None,
            "tytul_przelewu": self._tytul.text() or None,
        }
