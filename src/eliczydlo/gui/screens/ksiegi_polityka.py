"""Ekran „Księgowość > Polityka rachunkowości” (tylko księgi handlowe).

Odczyt i zapis idą przez `polecenia` (ta sama funkcja co strona i CLI):
`pobierz_polityke_rachunkowosci` i `ustal_polityke_rachunkowosci`. Ekran nie
liczy i nie formatuje, a wszystkie pola wyboru zaczynają PUSTE: program nie
wpisuje za jednostkę załącznika, wariantu ani uproszczeń, bo każde z nich jest
decyzją uchwały, a nie wartością domyślną. Zapis z puste polem zatrzymuje
formularz, a odmowę usługi pokazuje komunikat domenowy.

Zmiana polityki zaczyna działać od pierwszego dnia roku obrotowego. Poprzednia
polityka zostaje domknięta dniem poprzedzającym, a nie nadpisana, więc okresy
zamknięte nadal liczą się regułami, które wtedy obowiązywały. Polityka
startująca w dniu, od którego już jest wiersz niezamkniętego okresu, go zastępuje.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.polecenia import WYBORY_POLITYKI, DanePolityki, WierszPolityki
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    PanelSzczegolow,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy

_POL_DANE = "ksiegi_polityka_dane"
_POL_USTAL = "ksiegi_polityka_ustal"

_KOLUMNY = ("Obowiązuje od", "Obowiązuje do", "Uchwała", "Załącznik", "RZiS", "Próg RMK")

#: Etykiety pól formularza do komunikatu „Uzupełnij: …”. Konto emerytalne jest
#: jedynym polem opcjonalnym, więc nie ma go tutaj.
_ETYKIETY_WYMAGANYCH: dict[str, str] = {
    "obowiazuje_od_tekst": "obowiązuje od",
    "uchwala_data_tekst": "data uchwały",
    "uchwala_oznaczenie": "oznaczenie uchwały",
    "zalacznik_sprawozdania": "załącznik sprawozdania",
    "wariant_rzis": "wariant RZiS",
    "odroczony_podatek": "odroczony podatek",
    "amortyzacja_bilansowa": "amortyzacja bilansowa",
    "prog_istotnosci_tekst": "próg istotności RMK",
    "leasing": "leasing",
    "rachunek_przeplywow": "rachunek przepływów",
}


def _wypelnij_wybor(combo: QComboBox, pozycje: tuple[tuple[str, str], ...]) -> None:
    for wartosc, etykieta in pozycje:
        combo.addItem(etykieta, userData=wartosc)
    # Bez wstępnego wyboru: pozycji uchwały nie wybiera program.
    combo.setCurrentIndex(-1)


def _wartosc(combo: QComboBox) -> str:
    dane = combo.currentData()
    return "" if dane is None else str(dane)


class _PolitykaDialog(QDialog):
    """Formularz pozycji pakietu uproszczeń i dat. Wszystkie pola startują puste."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ustal politykę rachunkowości")

        self._obowiazuje_od = QLineEdit()
        self._obowiazuje_od.setPlaceholderText("RRRR-MM-DD, pierwszy dzień roku obrotowego")
        self._uchwala_data = QLineEdit()
        self._uchwala_data.setPlaceholderText("RRRR-MM-DD")
        self._uchwala = QLineEdit()
        self._uchwala.setPlaceholderText("np. Uchwała nr 1/2027 Zgromadzenia Wspólników")

        self._zalacznik = QComboBox()
        _wypelnij_wybor(self._zalacznik, WYBORY_POLITYKI["zalacznik_sprawozdania"])
        self._wariant = QComboBox()
        _wypelnij_wybor(self._wariant, WYBORY_POLITYKI["wariant_rzis"])
        self._odroczony = QComboBox()
        _wypelnij_wybor(self._odroczony, WYBORY_POLITYKI["odroczony_podatek"])
        # Jedyna wartość, którą przyjmuje usługa dla spółki (patrz `klienci.polecenia`).
        self._amortyzacja = QComboBox()
        _wypelnij_wybor(self._amortyzacja, WYBORY_POLITYKI["amortyzacja_bilansowa"])
        self._leasing = QComboBox()
        _wypelnij_wybor(self._leasing, WYBORY_POLITYKI["leasing"])
        self._przeplywy = QComboBox()
        _wypelnij_wybor(self._przeplywy, WYBORY_POLITYKI["rachunek_przeplywow"])

        self._prog = QLineEdit()
        self._prog.setPlaceholderText("np. 500,00")
        self._konto = QLineEdit()
        self._konto.setPlaceholderText("opcjonalnie, np. 405.EMER")

        self._wycena = QPlainTextEdit()
        self._wycena.setPlaceholderText("opcjonalnie: metody wyceny aktywów i pasywów z uchwały (dokumentacja, art. 10 UoR)")
        self._wycena.setMaximumHeight(90)

        formularz = QFormLayout()
        formularz.addRow("Obowiązuje od:", self._obowiazuje_od)
        formularz.addRow("Data uchwały:", self._uchwala_data)
        formularz.addRow("Uchwała:", self._uchwala)
        formularz.addRow("Załącznik sprawozdania:", self._zalacznik)
        formularz.addRow("Wariant RZiS:", self._wariant)
        formularz.addRow("Odroczony podatek:", self._odroczony)
        formularz.addRow("Amortyzacja bilansowa:", self._amortyzacja)
        formularz.addRow("Leasing:", self._leasing)
        formularz.addRow("Rachunek przepływów:", self._przeplywy)
        formularz.addRow("Próg istotności RMK (zł):", self._prog)
        formularz.addRow("Konto emerytalne:", self._konto)
        formularz.addRow("Metody wyceny:", self._wycena)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def wartosci(self) -> dict[str, str]:
        return {
            "obowiazuje_od_tekst": self._obowiazuje_od.text().strip(),
            "uchwala_data_tekst": self._uchwala_data.text().strip(),
            "uchwala_oznaczenie": self._uchwala.text().strip(),
            "zalacznik_sprawozdania": _wartosc(self._zalacznik),
            "wariant_rzis": _wartosc(self._wariant),
            "odroczony_podatek": _wartosc(self._odroczony),
            "amortyzacja_bilansowa": _wartosc(self._amortyzacja),
            "prog_istotnosci_tekst": self._prog.text().strip(),
            "leasing": _wartosc(self._leasing),
            "rachunek_przeplywow": _wartosc(self._przeplywy),
            "konto_emerytalne": self._konto.text().strip(),
            "metoda_wyceny": self._wycena.toPlainText().strip(),
        }

    def _sprobuj_zaakceptowac(self) -> None:
        wartosci = self.wartosci()
        brakujace = [etykieta for klucz, etykieta in _ETYKIETY_WYMAGANYCH.items() if not wartosci[klucz]]
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()


class EkranPolityka(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._dane: DanePolityki | None = None

        self._naglowek = naglowek_ekranu("Księgowość — Polityka rachunkowości")
        self._zaslona = NakladkaZajetosci(self)

        self._etykieta_biezaca = QLabel("")
        self._etykieta_biezaca.setWordWrap(True)
        self._etykieta_opis = QLabel(
            "Zmiana obowiązuje od pierwszego dnia roku obrotowego, nawet gdy uchwała zapadła "
            "później. Poprzednia polityka zostaje domknięta dniem poprzedzającym, a okresy już "
            "zamknięte nadal liczą się regułami, które wtedy obowiązywały. Polityka "
            "zaczynająca się w dniu, od którego jest już wpis niezamkniętego okresu, go zastępuje."
        )
        self._etykieta_opis.setWordWrap(True)
        self._etykieta_opis.setProperty("rola", "podpis")

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._szczegoly_puste = QLabel("Zaznacz wersję polityki w tabeli, aby zobaczyć jej uproszczenia.")
        self._szczegoly_puste.setWordWrap(True)
        self._panel_szczegolow = PanelSzczegolow()
        self._panel_szczegolow.setVisible(False)

        self._przycisk_ustal = QPushButton("Ustal politykę…")
        self._przycisk_ustal.setProperty("rola", "glowny")
        self._przycisk_ustal.clicked.connect(self._ustal)

        karta_polityka = Karta("Polityka rachunkowości")
        karta_polityka.dodaj(self._etykieta_biezaca)
        karta_polityka.dodaj(self._etykieta_opis)
        karta_polityka.dodaj(self._tabela, 1)
        karta_polityka.dodaj(self._przycisk_ustal)

        karta_szczegoly = Karta("Szczegóły wersji")
        karta_szczegoly.dodaj(self._szczegoly_puste)
        karta_szczegoly.dodaj(self._panel_szczegolow)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(karta_polityka)
        uklad_tresci.addWidget(karta_szczegoly)

        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QHBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (_POL_DANE, _POL_USTAL):
            router.zarejestruj(id_polecenia, self._blad)

        # Po podłączeniu sygnałów i routera, jak w `profile_podatkowe`: szybka odpowiedź
        # wątku roboczego nie może trafić w zero słuchaczy.
        self.odswiez()

    def odswiez(self) -> None:
        self._ustaw_zajety(True)
        self._zaslona.pokaz("Wczytywanie polityki…")
        self._kontekst.wyslij(self._watek, _POL_DANE, polecenia.pobierz_polityke_rachunkowosci)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zasłona schowana tutaj, bo zlecenie z poprzedniego podmiotu nigdy nie wróci
        # na ten ekran (`przyjmij` je odrzuci) i zasłona zostałaby na stałe.
        self._zaslona.ukryj()
        self._dane = None
        self._tabela.setRowCount(0)
        self._etykieta_biezaca.setText("")
        self._panel_szczegolow.setVisible(False)
        self._szczegoly_puste.setVisible(True)
        self._ustaw_stan_przyciskow()

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DANE:
            self._ustaw_zajety(False)
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_USTAL:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Polityka zapisana",
                f"Zapisano politykę rachunkowości nr {wynik}. Poprzednia, jeśli była, "
                "została domknięta dniem poprzedzającym albo zastąpiona (okres niezamknięty).",
            )
            self.odswiez()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _pokaz_dane(self, dane: DanePolityki) -> None:
        self._dane = dane
        self._etykieta_biezaca.setText(dane.komunikat_biezaca)
        self._tabela.setRowCount(len(dane.wiersze))
        for numer, wiersz in enumerate(dane.wiersze):
            komorki = (
                wiersz.obowiazuje_od,
                wiersz.obowiazuje_do,
                wiersz.uchwala,
                wiersz.zalacznik,
                wiersz.wariant_rzis,
                wiersz.prog_rmk,
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela.setItem(numer, kolumna, QTableWidgetItem(tekst))
        self._tabela.clearSelection()
        self._selekcja_zmieniona()

    def _zaznaczony_wiersz(self) -> WierszPolityki | None:
        if self._dane is None:
            return None
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        numer = indeksy[0].row()
        return self._dane.wiersze[numer] if numer < len(self._dane.wiersze) else None

    def _selekcja_zmieniona(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            self._panel_szczegolow.setVisible(False)
            self._szczegoly_puste.setVisible(True)
            return
        self._panel_szczegolow.ustaw(
            (
                ("Obowiązuje od", wiersz.obowiazuje_od),
                ("Obowiązuje do", wiersz.obowiazuje_do),
                ("Uchwała", wiersz.uchwala),
                ("Załącznik sprawozdania", wiersz.zalacznik),
                ("Wariant RZiS", wiersz.wariant_rzis),
                ("Odroczony podatek", wiersz.odroczony_podatek),
                ("Amortyzacja bilansowa", wiersz.amortyzacja_bilansowa),
                ("Leasing", wiersz.leasing),
                ("Rachunek przepływów", wiersz.rachunek_przeplywow),
                ("Próg istotności RMK", wiersz.prog_rmk),
                ("Konto emerytalne", wiersz.konto_emerytalne),
                ("Metody wyceny", wiersz.metoda_wyceny),
                ("Uproszczenia", "; ".join(wiersz.uproszczenia)),
            )
        )
        self._szczegoly_puste.setVisible(False)
        self._panel_szczegolow.setVisible(True)

    def _ustal(self) -> None:
        dialog = _PolitykaDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USTAL,
            polecenia.ustal_polityke_rachunkowosci,
            opis=f"Ustalenie polityki rachunkowości od {wartosci['obowiazuje_od_tekst']}.",
            **wartosci,
        )

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_ustal.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Zapisywanie…")
        else:
            self._zaslona.ukryj()
