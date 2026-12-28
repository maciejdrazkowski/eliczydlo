"""Panel „Zeznanie CIT-8” w oknie: odpowiedzi człowieka, odczyt odpowiedzi i plik XML.

Przyciski wołają te same funkcje co CLI `cit cit8` i strona `/cit/cit8`
(`klienci.polecenia`). Okno niczego nie liczy: pokazuje to, co zwróci usługa, albo
odmowę. Straty z lat ubiegłych (wpis i odliczenie) idą tymi samymi funkcjami co
`cit cit8 strata`, a limity 50% i 5 000 000 zł sprawdza usługa."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QHeaderView,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, potwierdz_nieodwracalne
from eliczydlo.gui.pliki_zdalne import PrzyciskPlikuSerwera, opis_pliku
from eliczydlo.gui.powloka import zastosuj_wyglad_tabeli
from eliczydlo.gui.uklady import PoleWyboruZawijane, RzadZawijany
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.cit8 import Cit8Wynik

if TYPE_CHECKING:
    from eliczydlo.gui.watek_bazy import WatekBazy

_POL_ODPOWIEDZ = "cit8_odpowiedz"
_POL_ODCZYT = "cit8_odczyt"
_POL_PLIK = "cit8_plik"
_POL_STRATA = "cit8_strata"
_POL_ODLICZENIE = "cit8_odliczenie"
_POL_USUNIECIE_ODLICZENIA = "cit8_usuniecie_odliczenia"
_POL_USUNIECIE_STRATY = "cit8_usuniecie_straty"
_POL_STRATY_ODCZYT = "cit8_straty_odczyt"
_KOD_PLIK_ISTNIEJE = "podatki.cit8_plik_istnieje"

_KOLUMNY_STRAT = ("Rok powstania", "Kwota", "Źródło", "Odliczenia")

_ZDANIE_PUSTE = "Wybierz rok zeznania, potem pytanie i odpowiedź."


def _rok_z(pole: QSpinBox) -> int | None:
    rok = pole.value()
    return rok if rok >= 2000 else None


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
        #: Rok, za który poszło ostatnie zlecenie odczytu: tekst odczytu podaje go wprost.
        self._rok_odczytu: int | None = None
        #: Rok, za który poszło ostatnie zlecenie zapisu pliku: pytanie o nadpisanie i jego ponowienie dotyczą tego roku,
        #: nie roku przestawionego w selektorze w trakcie pytania.
        self._rok_pliku: int | None = None

        self._otworz_plik = PrzyciskPlikuSerwera(watek, self, nazwa_rodzaju="plik XML CIT-8")
        self._pole = QComboBox()
        # Pozycje pytań są długie: bez tego limitu lista ciągnęłaby szerokość całego wiersza odpowiedzi.
        self._pole.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._pole.setMinimumContentsLength(20)
        for pole, etykieta in polecenia.ETYKIETY_ODPOWIEDZI_CIT8.items():
            self._pole.addItem(etykieta, pole)
        self._wartosc = QComboBox()
        self._wartosc.addItem("— wybierz —", "")
        self._wartosc.addItem("tak", "1")
        self._wartosc.addItem("nie", "2")

        self._przycisk_odpowiedz = QPushButton("Zapisz odpowiedź")
        self._przycisk_odczyt = QPushButton("Pokaż odpowiedzi")
        self._przycisk_plik = QPushButton("Zapisz plik XML CIT-8")

        self._rok_straty = QSpinBox()
        self._rok_straty.setRange(0, 2100)
        self._rok_straty.setSpecialValueText("wybierz rok")
        self._rok_straty.setValue(0)
        self._kwota_straty = QLineEdit()
        self._kwota_straty.setPlaceholderText("np. 100000,00")
        self._przycisk_strata = QPushButton("Zapisz stratę")
        self._przycisk_usun_strate = QPushButton("Usuń stratę z roku")

        self._strata_odliczenia = QSpinBox()
        self._strata_odliczenia.setRange(0, 2100)
        self._strata_odliczenia.setSpecialValueText("wybierz rok")
        self._strata_odliczenia.setValue(0)
        self._kwota_odliczenia = QLineEdit()
        self._kwota_odliczenia.setPlaceholderText("np. 50000,00")
        dzis = date.today()
        self._jednorazowe = PoleWyboruZawijane(
            f"jednorazowo do {rejestr_regul.liczba_tekst(rejestr_regul.CIT_STRATA_LIMIT_JEDNORAZOWY, dzis)} zł "
            f"(zamiast do {rejestr_regul.procent_tekst(rejestr_regul.CIT_STRATA_UDZIAL_ROCZNY, dzis)}% straty)"
        )
        self._przycisk_odliczenie = QPushButton("Zapisz odliczenie za rok zeznania")
        self._przycisk_usun_odliczenie = QPushButton("Usuń odliczenie za rok zeznania")

        self._tabela_strat = QTableWidget(0, len(_KOLUMNY_STRAT))
        self._tabela_strat.setHorizontalHeaderLabels(_KOLUMNY_STRAT)
        self._tabela_strat.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        zastosuj_wyglad_tabeli(self._tabela_strat)
        self._tabela_strat.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

        self._komunikat = QLabel(_ZDANIE_PUSTE)
        # Odmowa usługi ma kilkaset znaków: bez zawijania QLabel rozpycha okno, a tekst może się uciąć.
        self._komunikat.setWordWrap(True)
        self._komunikat.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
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

        uklad_strata = RzadZawijany()
        uklad_strata.addWidget(QLabel("Strata z roku:"))
        uklad_strata.addWidget(self._rok_straty)
        uklad_strata.addWidget(QLabel("kwota (zł):"))
        uklad_strata.addWidget(self._kwota_straty, 1)
        uklad_strata.addWidget(self._przycisk_strata)
        uklad_strata.addWidget(self._przycisk_usun_strate)

        uklad_odliczenie = RzadZawijany()
        uklad_odliczenie.addWidget(QLabel("Odliczenie straty z roku:"))
        uklad_odliczenie.addWidget(self._strata_odliczenia)
        uklad_odliczenie.addWidget(QLabel("kwota (zł):"))
        uklad_odliczenie.addWidget(self._kwota_odliczenia, 1)
        uklad_odliczenie.addWidget(self._jednorazowe)
        uklad_odliczenie.addWidget(self._przycisk_odliczenie)
        uklad_odliczenie.addWidget(self._przycisk_usun_odliczenie)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_rok)
        uklad.addLayout(uklad_odpowiedz)
        uklad.addLayout(uklad_przyciski)
        uklad.addLayout(uklad_strata)
        uklad.addLayout(uklad_odliczenie)
        uklad.addWidget(QLabel("Straty z lat ubiegłych (art. 7 ust. 5):"))
        uklad.addWidget(self._tabela_strat)
        uklad.addWidget(self._komunikat)
        uklad.addWidget(self._otworz_plik)
        uklad.addWidget(self._odczyt)
        uklad.addWidget(self._wydruk)

        self._przycisk_odpowiedz.clicked.connect(self._zapisz_odpowiedz)
        self._przycisk_odczyt.clicked.connect(self._pokaz_odpowiedzi)
        self._przycisk_plik.clicked.connect(self._zapisz_plik)
        self._przycisk_strata.clicked.connect(self._zapisz_strate)
        self._przycisk_usun_strate.clicked.connect(self._usun_strate)
        self._przycisk_odliczenie.clicked.connect(self._zapisz_odliczenie)
        self._przycisk_usun_odliczenie.clicked.connect(self._usun_odliczenie)
        self._rok.valueChanged.connect(self._zmiana_roku)
        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        for id_polecenia in (
            _POL_ODPOWIEDZ,
            _POL_ODCZYT,
            _POL_PLIK,
            _POL_STRATA,
            _POL_ODLICZENIE,
            _POL_USUNIECIE_ODLICZENIA,
            _POL_USUNIECIE_STRATY,
            _POL_STRATY_ODCZYT,
        ):
            self._watek.router_bledow.zarejestruj(id_polecenia, self._blad)

    def _rok_zeznania(self) -> int | None:
        return _rok_z(self._rok)

    def _zmiana_roku(self, _wartosc: int) -> None:
        # Odczyt i wydruk dotyczą jednego roku: po zmianie roku stare wiersze nie mogą wisieć pod nowym.
        self._wyczysc_wyniki()

    def _wyczysc_wyniki(self) -> None:
        self._odczyt.clear()
        self._wydruk.clear()
        self._komunikat.setToolTip("")
        # Przycisk pobiera plik zapisany dla roku, który właśnie zniknął z ekranu; bez wyniku nie może wskazywać pliku.
        self._otworz_plik.ustaw_plik(None)
        # Komunikat „Plik zapisany…” dotyczy wydruku, który właśnie zniknął, więc nie może zostać pod pustym ekranem.
        if self._komunikat.text().startswith("Plik zapisany"):
            self._komunikat.setText(_ZDANIE_PUSTE)

    def _uniewaznij_wyniki(self, komunikat: str) -> None:
        """Zmiana straty albo odpowiedzi zmienia dane zeznania, więc wydruk i plik z eksportu przestają obowiązywać.
        Ekran ich nie wskazuje, a gdy plik był, komunikat mówi, żeby zapisać go ponownie."""
        byl_plik = self._otworz_plik._sciezka is not None
        self._wyczysc_wyniki()
        if byl_plik:
            komunikat = f"{komunikat} Plik XML za rok trzeba zapisać ponownie."
        self._komunikat.setText(komunikat)

    def _zapisz_odpowiedz(self) -> None:
        rok = self._rok_zeznania()
        if rok is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania.")
            return
        if not self._wartosc.currentData():
            self._komunikat.setText("Wybierz odpowiedź „tak” albo „nie”.")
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
        # Odpowiedź należy do jednego pytania, więc następne zaczyna od pustego wyboru.
        self._wartosc.setCurrentIndex(0)

    def _pokaz_odpowiedzi(self) -> None:
        rok = self._rok_zeznania()
        if rok is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania.")
            return
        self._rok_odczytu = rok
        self._odczyt.clear()
        self._kontekst.wyslij(
            self._watek,
            _POL_ODCZYT,
            polecenia.odpowiedzi_cit8,
            rok=rok,
            opis=f"Odczyt odpowiedzi CIT-8 za {rok}",
        )

    def _zapisz_plik(self, *_args: object, nadpisz: bool = False, rok: int | None = None) -> None:
        rok = self._rok_zeznania() if rok is None else rok
        if rok is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania.")
            return
        self._rok_pliku = rok
        self._wyczysc_wyniki()
        self._przycisk_plik.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_PLIK,
            polecenia.zapisz_xml_cit8,
            rok,
            opis=f"Plik XML CIT-8 za {rok}",
            nadpisz=nadpisz,
        )

    def _zapisz_strate(self) -> None:
        rok_powstania = _rok_z(self._rok_straty)
        if rok_powstania is None:
            self._komunikat.setText("Najpierw wybierz rok powstania straty.")
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_STRATA,
            polecenia.zapisz_strate_cit8,
            rok_powstania=rok_powstania,
            kwota_tekst=self._kwota_straty.text(),
            opis=f"Strata CIT z {rok_powstania}",
        )

    def _usun_strate(self) -> None:
        rok_powstania = _rok_z(self._rok_straty)
        if rok_powstania is None:
            self._komunikat.setText("Najpierw wybierz rok powstania straty.")
            return
        if not potwierdz_nieodwracalne(
            self,
            f"Usunąć stratę CIT z {rok_powstania}?",
            "Strata znika z ewidencji. Strata z odliczeniami najpierw traci odliczenia.",
            "Program usunie wpis straty z bazy.",
        ):
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_USUNIECIE_STRATY,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_strate_cit8),
            rok_powstania=rok_powstania,
            opis=f"Usunięcie straty CIT z {rok_powstania}",
        )

    def _zapisz_odliczenie(self) -> None:
        rok = self._rok_zeznania()
        rok_powstania = _rok_z(self._strata_odliczenia)
        if rok is None or rok_powstania is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania i rok powstania straty.")
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ODLICZENIE,
            polecenia.odlicz_strate_cit8,
            rok_powstania=rok_powstania,
            rok=rok,
            kwota_tekst=self._kwota_odliczenia.text(),
            jednorazowe=self._jednorazowe.isChecked(),
            opis=f"Odliczenie straty CIT z {rok_powstania} za {rok}",
        )

    def showEvent(self, zdarzenie) -> None:  # noqa: N802 (nazwa Qt)
        # Straty czyta się przy każdym pokazaniu: panel powstaje przed wpięciem w okno (kontekst
        # powłoki wiąże się dopiero z wpiętym ekranem), a odczyt jest lokalny i tani.
        super().showEvent(zdarzenie)
        self._odswiez_straty()

    def _odswiez_straty(self) -> None:
        """Straty z lat ubiegłych całej firmy: ta sama funkcja co CLI `cit cit8 straty` i strona."""
        self._kontekst.wyslij(self._watek, _POL_STRATY_ODCZYT, polecenia.wiersze_strat_cit8)

    def _wypelnij_straty(self, wiersze: Sequence[Sequence[str]]) -> None:
        self._tabela_strat.setRowCount(len(wiersze))
        for wiersz, strata in enumerate(wiersze):
            for kolumna, tekst in enumerate(strata):
                self._tabela_strat.setItem(wiersz, kolumna, QTableWidgetItem(tekst))

    def _usun_odliczenie(self) -> None:
        rok = self._rok_zeznania()
        rok_powstania = _rok_z(self._strata_odliczenia)
        if rok is None or rok_powstania is None:
            self._komunikat.setText("Najpierw wybierz rok zeznania i rok powstania straty.")
            return
        if not potwierdz_nieodwracalne(
            self,
            f"Usunąć odliczenie straty z {rok_powstania} za {rok}?",
            "Strata wraca do kwoty pozostałej do odliczenia. Zeznanie za ten rok trzeba wyeksportować ponownie.",
            "Program usunie wpis odliczenia z bazy.",
        ):
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_USUNIECIE_ODLICZENIA,
            potwierdzone_w_dialogu(self._watek, polecenia.usun_odliczenie_straty_cit8),
            rok_powstania=rok_powstania,
            rok=rok,
            opis=f"Usunięcie odliczenia straty CIT z {rok_powstania} za {rok}",
        )

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if id_polecenia not in (
            _POL_ODPOWIEDZ,
            _POL_ODCZYT,
            _POL_PLIK,
            _POL_STRATA,
            _POL_ODLICZENIE,
            _POL_USUNIECIE_ODLICZENIA,
            _POL_USUNIECIE_STRATY,
            _POL_STRATY_ODCZYT,
        ):
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_plik.setEnabled(True)
        if id_polecenia == _POL_STRATY_ODCZYT:
            self._wypelnij_straty(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ODPOWIEDZ:
            self._uniewaznij_wyniki("Odpowiedź zapisana.")
            # Odczyt ma pokazywać stan po zapisie, a nie wartość sprzed niego.
            self._pokaz_odpowiedzi()
        elif id_polecenia == _POL_ODCZYT:
            assert isinstance(wynik, dict)
            self._odczyt.setPlainText(self._tekst_odczytu(wynik))
        elif id_polecenia == _POL_STRATA:
            self._uniewaznij_wyniki("Strata zapisana.")
            self._odswiez_straty()
        elif id_polecenia == _POL_ODLICZENIE:
            self._uniewaznij_wyniki("Odliczenie straty zapisane.")
            self._odswiez_straty()
        elif id_polecenia == _POL_USUNIECIE_ODLICZENIA:
            self._uniewaznij_wyniki("Odliczenie straty usunięte.")
            self._odswiez_straty()
        elif id_polecenia == _POL_USUNIECIE_STRATY:
            self._uniewaznij_wyniki("Strata usunięta.")
            self._odswiez_straty()
        else:
            assert isinstance(wynik, Cit8Wynik)
            self._komunikat.setText("Plik zapisany i zwalidowany schematem XSD. Plik do urzędu wysyła właściciel sam.")
            self._wydruk.setPlainText(polecenia.wydruk_kontrolny_cit8(wynik))
            self._komunikat.setToolTip(opis_pliku(wynik.sciezka, tryb_zdalny=self._watek.tryb_zdalny))
            self._otworz_plik.ustaw_plik(wynik.sciezka)
            # Eksport zapisuje stratę zamkniętego roku (uslugi.cit8, `_uzgodnij_strate_zamknietego_roku`),
            # więc tabela strat firmy musi być czytana od nowa po każdym eksporcie.
            self._odswiez_straty()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._przycisk_plik.setEnabled(True)
        if id_polecenia == _POL_PLIK and getattr(wyjatek, "kod", None) == _KOD_PLIK_ISTNIEJE:
            # Plik za rok już jest: zastąpienie to świadoma decyzja, nie domyślne zachowanie eksportu.
            rok = self._rok_pliku
            if potwierdz_nieodwracalne(
                self,
                f"Zastąpić plik CIT-8 za {rok}?",
                "Plik zeznania za ten rok już istnieje. Zastąpienie zostanie zapisane w dzienniku zdarzeń.",
                "Program zastąpi plik nową treścią.",
            ):
                self._zapisz_plik(nadpisz=True, rok=rok)
            return
        self._komunikat.setText(str(wyjatek))

    def _tekst_odczytu(self, odpowiedzi: dict[str, str]) -> str:
        if not odpowiedzi:
            return f"Brak odpowiedzi za {self._rok_odczytu}."
        wiersze = [f"Odpowiedzi CIT-8 za {self._rok_odczytu}:"]
        wiersze += [
            f"{polecenia.ETYKIETY_ODPOWIEDZI_CIT8[pole]}: {'tak' if wartosc == '1' else 'nie'}"
            for pole, wartosc in odpowiedzi.items()
        ]
        return "\n".join(wiersze)

    def wyczysc(self) -> None:
        """Po przełączeniu podmiotu: nie zostawiaj odpowiedzi ani wydruku jednej firmy pod nazwą drugiej."""
        self._komunikat.setText(_ZDANIE_PUSTE)
        self._odczyt.clear()
        self._wydruk.clear()
        self._otworz_plik.ustaw_plik(None)
        self._kwota_straty.clear()
        self._kwota_odliczenia.clear()
        self._przycisk_plik.setEnabled(True)
        self._odswiez_straty()
