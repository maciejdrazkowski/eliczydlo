"""Panel „Zeznanie CIT-8” w oknie: odpowiedzi człowieka, odczyt odpowiedzi i plik XML.

Przyciski wołają te same funkcje co CLI `cit cit8` i strona `/cit/cit8`
(`klienci.polecenia`). Okno niczego nie liczy: pokazuje to, co zwróci usługa, albo
odmowę. Straty z lat ubiegłych wpisuje się w CLI i na stronie (decyzja: okno obsługuje
odpowiedzi i plik, bo tylko tego wymaga zlecenie dla okna)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu
from eliczydlo.gui.pliki_zdalne import opis_pliku

if TYPE_CHECKING:
    from eliczydlo.gui.watek_bazy import WatekBazy

_POL_ODPOWIEDZ = "cit8_odpowiedz"
_POL_ODCZYT = "cit8_odczyt"
_POL_PLIK = "cit8_plik"

_ZDANIE_PUSTE = "Wybierz rok zeznania, potem pytanie i odpowiedź."


class PanelCit8(QGroupBox):
    """Zeznanie CIT-8 za wybrany rok: pytania bez źródła, odczyt i plik XML."""

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__("Zeznanie CIT-8 (plik XML)", parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, lambda _entity_id: self.wyczysc())

        self._rok = QSpinBox()
        self._rok.setRange(0, 2100)
        self._rok.setSpecialValueText("wybierz rok")
        self._rok.setValue(0)

        self._pole = QComboBox()
        for pole, etykieta in polecenia.ETYKIETY_ODPOWIEDZI_CIT8.items():
            self._pole.addItem(etykieta, pole)
        self._wartosc = QComboBox()
        self._wartosc.addItem("tak", "1")
        self._wartosc.addItem("nie", "2")

        self._przycisk_odpowiedz = QPushButton("Zapisz odpowiedź")
        self._przycisk_odczyt = QPushButton("Pokaż odpowiedzi")
        self._przycisk_plik = QPushButton("Zapisz plik XML CIT-8")

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        self._odczyt = QPlainTextEdit()
        self._odczyt.setReadOnly(True)
        self._wydruk = QPlainTextEdit()
        self._wydruk.setReadOnly(True)

        uklad_rok = QHBoxLayout()
        uklad_rok.addWidget(QLabel("Rok:"))
        uklad_rok.addWidget(self._rok)
        uklad_rok.addStretch(1)

        uklad_odpowiedz = QHBoxLayout()
        uklad_odpowiedz.addWidget(self._pole, 1)
        uklad_odpowiedz.addWidget(self._wartosc)
        uklad_odpowiedz.addWidget(self._przycisk_odpowiedz)

        uklad_przyciski = QHBoxLayout()
        uklad_przyciski.addWidget(self._przycisk_odczyt)
        uklad_przyciski.addWidget(self._przycisk_plik)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_rok)
        uklad.addLayout(uklad_odpowiedz)
        uklad.addLayout(uklad_przyciski)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._odczyt)
        uklad.addWidget(self._wydruk)

        self._przycisk_odpowiedz.clicked.connect(self._zapisz_odpowiedz)
        self._przycisk_odczyt.clicked.connect(self._pokaz_odpowiedzi)
        self._przycisk_plik.clicked.connect(self._zapisz_plik)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in (_POL_ODPOWIEDZ, _POL_ODCZYT, _POL_PLIK):
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)

    def _rok_zeznania(self) -> int | None:
        rok = self._rok.value()
        return rok if rok >= 2000 else None

    def _zapisz_odpowiedz(self) -> None:
        rok = self._rok_zeznania()
        if rok is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania.")
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ODPOWIEDZ,
            polecenia.odpowiedz_cit8,
            rok=rok,
            pole=self._pole.currentData(),
            wartosc=self._wartosc.currentData(),
            opis=f"Odpowiedź CIT-8 za {rok}",
        )

    def _pokaz_odpowiedzi(self) -> None:
        rok = self._rok_zeznania()
        if rok is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania.")
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ODCZYT,
            polecenia.odpowiedzi_cit8,
            rok=rok,
            opis=f"Odczyt odpowiedzi CIT-8 za {rok}",
        )

    def _zapisz_plik(self) -> None:
        rok = self._rok_zeznania()
        if rok is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania.")
            return
        self._przycisk_plik.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_PLIK,
            polecenia.zapisz_xml_cit8,
            rok,
            opis=f"Plik XML CIT-8 za {rok}",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in (_POL_ODPOWIEDZ, _POL_ODCZYT, _POL_PLIK):
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_plik.setEnabled(True)
        if id_polecenia == _POL_ODPOWIEDZ:
            self._komunikat.setText("Odpowiedź zapisana.")
        elif id_polecenia == _POL_ODCZYT:
            assert isinstance(wynik, dict)
            self._odczyt.setPlainText(
                "\n".join(f"{pole}: {'tak' if wartosc == '1' else 'nie'}" for pole, wartosc in wynik.items())
                or "Brak odpowiedzi za ten rok."
            )
        else:
            self._komunikat.setText("Plik zapisany i zwalidowany schematem XSD. Plik do urzędu wysyła właściciel sam.")
            self._wydruk.setPlainText(polecenia.wydruk_kontrolny_cit8(wynik))
            self._komunikat.setToolTip(opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_plik.setEnabled(True)
        self._komunikat.setText(str(wyjatek))

    def wyczysc(self) -> None:
        """Po przełączeniu podmiotu: nie zostawiaj odpowiedzi ani wydruku jednej firmy pod nazwą drugiej."""
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._odczyt.clear()
        self._wydruk.clear()
        self._przycisk_plik.setEnabled(True)
