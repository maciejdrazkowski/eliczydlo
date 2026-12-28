"""Ekran „Podatki i deklaracje > PIT-11 i danina".

Dwie części jednego ekranu, bo czytają ten sam składnik skali: lista
informacji od płatnika za rok (PIT-11, PIT-11A, PIT-40A) z dodaniem i
usunięciem, oraz wynik daniny solidarnościowej za ten rok z wydrukiem.

Okno niczego nie liczy i nie sprawdza kwot: napisy z formularza idą do
`polecenia.zapisz_informacje_pit11`, a parsowanie, odmowy (strata, brak
PIT-11 przy zbiegu tytułów) i arytmetyka siedzą w usługach. Odmowa daniny
wraca pod wynik w tym ekranie, a nie w okienku, bo brak wyniku jest stanem
roku, nie usterką.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from typing import Any, TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core import zegar
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import (
    Karta,
    NakladkaZajetosci,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.podatki.danina_solidarnosciowa import DaninaSolidarnosciowa
from eliczydlo.uslugi.pit37 import InformacjaPit

if TYPE_CHECKING:
    # Tylko adnotacje: reguła 3 zakazuje `decimal` w `gui/**` w czasie działania.
    from decimal import Decimal
    from pathlib import Path

_POL_LISTA = "pit11_danina_lista"
_POL_DANINA = "pit11_danina_danina"
_POL_DODAJ = "pit11_danina_dodaj"
_POL_USUN = "pit11_danina_usun"
_POL_WYDRUK = "pit11_danina_wydruk"

_KOLUMNY = (
    "Rodzaj",
    "Płatnik",
    "NIP",
    "Źródło",
    "Przychód",
    "Koszty",
    "Dochód",
    "Zaliczka",
    "Składki społeczne",
)


class _DodajInformacjeDialog(QDialog):
    """Formularz jednej informacji od płatnika. Pola odpowiadają argumentom
    `polecenia.zapisz_informacje_pit11`; kwoty idą tekstem, a parsuje je usługa
    (ta sama granica co CLI `pit37 informacja-dodaj`)."""

    def __init__(self, rok: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Informacja od płatnika za {rok}")

        self._rodzaj = QComboBox()
        for rodzaj in polecenia.RODZAJE_INFORMACJI_PIT11:
            self._rodzaj.addItem(rodzaj, rodzaj)
        self._platnik = QLineEdit()
        self._nip = QLineEdit()
        self._nip.setPlaceholderText("10 cyfr, z sumą kontrolną")
        self._zrodlo = QComboBox()
        # Źródło wybiera człowiek z dokumentu płatnika: pozycja bez danych, a nie pierwsze źródło z listy.
        self._zrodlo.addItem("— wybierz —", None)
        for zrodlo in polecenia.ZRODLA_PIT11:
            self._zrodlo.addItem(polecenia.NAZWY_ZRODEL_PIT11[zrodlo], zrodlo)
        self._przychod = QLineEdit()
        self._koszty = QLineEdit()
        self._dochod = QLineEdit()
        self._zaliczka = QLineEdit()
        self._skladki = QLineEdit()
        self._skladki.setPlaceholderText("składki na ubezpieczenia społeczne")
        self._uwagi = QLineEdit()
        self._uwagi.setPlaceholderText("opcjonalnie")
        # Osobna informacja za inny okres (np. drugi PIT-11 po ponownym zatrudnieniu) wchodzi do
        # sumy obok pierwszej; bez tego pola usługa odmawia drugiej informacji tego samego płatnika.
        self._osobna = QCheckBox("To osobna informacja za inny okres, a nie korekta")

        formularz = QFormLayout()
        formularz.addRow("Rodzaj:", self._rodzaj)
        formularz.addRow("Płatnik:", self._platnik)
        formularz.addRow("NIP płatnika:", self._nip)
        formularz.addRow("Źródło przychodu:", self._zrodlo)
        formularz.addRow("Przychód:", self._przychod)
        formularz.addRow("Koszty uzyskania:", self._koszty)
        formularz.addRow("Dochód:", self._dochod)
        formularz.addRow("Zaliczka pobrana:", self._zaliczka)
        formularz.addRow("Składki społeczne:", self._skladki)
        formularz.addRow("Uwagi:", self._uwagi)
        formularz.addRow("", self._osobna)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        # Puste pola to odmowa z ich nazwami, nie zero: dokument płatnika wpisuje
        # każdą kwotę, a zero trzeba wpisać jawnie. Sprawdzenie formatu robi usługa.
        brakujace = [
            etykieta
            for etykieta, pole in (
                ("płatnik", self._platnik),
                ("NIP płatnika", self._nip),
                ("przychód", self._przychod),
                ("koszty uzyskania", self._koszty),
                ("dochód", self._dochod),
                ("zaliczka", self._zaliczka),
                ("składki społeczne", self._skladki),
            )
            if not pole.text().strip()
        ]
        if self._zrodlo.currentData() is None:
            brakujace.insert(0, "źródło przychodu")
        if brakujace:
            QMessageBox.warning(self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + ".")
            return
        self.accept()

    def wartosci(self) -> dict[str, Any]:
        return {
            "rodzaj_informacji": str(self._rodzaj.currentData()),
            "platnik_nazwa": self._platnik.text().strip(),
            "platnik_nip": self._nip.text().strip(),
            "zrodlo": str(self._zrodlo.currentData()),
            "przychod_tekst": self._przychod.text().strip(),
            "koszty_tekst": self._koszty.text().strip(),
            "dochod_tekst": self._dochod.text().strip(),
            "zaliczka_tekst": self._zaliczka.text().strip(),
            "skladki_tekst": self._skladki.text().strip(),
            # Pusta uwaga idzie jako napis pusty; usługa zamienia ją na brak (`None`).
            "uwagi": self._uwagi.text().strip(),
            "osobna_za_inny_okres": self._osobna.isChecked(),
        }


def _kwota(wartosc: Decimal) -> str:
    return formatuj_kwote(wartosc)


class EkranPit11Danina(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(self, watek, cfg.firma_nip, self._podmiot_zmieniony)
        self._informacje: tuple[InformacjaPit, ...] = ()
        self._danina: DaninaSolidarnosciowa | None = None
        self._w_toku = False
        self._oczekuje: set[object] = set()
        #: Rok każdego zlecenia lista i danina, w kolejności wysłania (odpowiedzi wracają po kolei).
        self._lata_zadan: dict[object, deque[int]] = {}

        self._naglowek = naglowek_ekranu("Podatki i deklaracje — PIT-11 i danina")
        self._zaslona = NakladkaZajetosci(self)

        self._rok = QSpinBox()
        # Najwyżej rok bieżący: `pit37.sprawdz_rok` odmawia roku przyszłego, więc spinbox
        # go nie oferuje. Dolna granica to zakres ekranu (lata przed 2020 nie są w jego oknie).
        # Zegar programu (`core.zegar`), nie data systemowa: spinbox i domyślny rok liczą się z tego samego czasu co usługi.
        self._rok.setRange(2020, zegar.teraz().year)
        # Informacja od płatnika dotyczy roku minionego, więc okno otwiera się na rok poprzedni.
        self._rok.setValue(zegar.teraz().year - 1)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        self._werdykt_informacji = QLabel()
        self._werdykt_informacji.setWordWrap(True)

        self._przycisk_dodaj = QPushButton("+ Dodaj informację…")
        self._przycisk_dodaj.setProperty("rola", "glowny")
        self._przycisk_dodaj.clicked.connect(self._dodaj)
        self._przycisk_usun = QPushButton("Usuń zaznaczoną…")
        self._przycisk_usun.setEnabled(False)
        self._przycisk_usun.clicked.connect(self._usun)

        pasek = QHBoxLayout()
        pasek.addWidget(self._przycisk_dodaj)
        pasek.addWidget(self._przycisk_usun)
        pasek.addStretch()
        pasek_pojemnik = QWidget()
        pasek_pojemnik.setLayout(pasek)

        karta_informacji = Karta("Informacje od płatnika za rok")
        karta_informacji.dodaj(pasek_pojemnik)
        karta_informacji.dodaj(self._tabela)
        karta_informacji.dodaj(self._werdykt_informacji)

        self._danina_tresc = QLabel()
        self._danina_tresc.setWordWrap(True)
        self._danina_tresc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._przycisk_wydruk = QPushButton("Zapisz wydruk daniny")
        self._przycisk_wydruk.setEnabled(False)
        self._przycisk_wydruk.clicked.connect(self._wydruk)
        # W trybie zdalnym wydruk leży na serwerze: panel pobiera go przyciskiem obok komunikatu.
        self._panel_wydruku = PanelPlikowSerwera(watek, self, nazwa_rodzaju="wydruk daniny")

        karta_danina = Karta("Danina solidarnościowa za rok")
        karta_danina.dodaj(self._danina_tresc)
        karta_danina.dodaj(self._przycisk_wydruk)
        karta_danina.dodaj(self._panel_wydruku)

        wybor_roku = QHBoxLayout()
        wybor_roku.addWidget(QLabel("Rok:"))
        wybor_roku.addWidget(self._rok)
        wybor_roku.addStretch()
        wybor_roku_pojemnik = QWidget()
        wybor_roku_pojemnik.setLayout(wybor_roku)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addWidget(wybor_roku_pojemnik)
        uklad_tresci.addWidget(karta_informacji)
        uklad_tresci.addWidget(karta_danina)
        uklad_tresci.addStretch()

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(tresc)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_DANINA, self._blad_daniny)
        for id_polecenia in (_POL_DODAJ, _POL_USUN, _POL_WYDRUK):
            router.zarejestruj(id_polecenia, self._blad)

        self._rok.valueChanged.connect(lambda _rok: self._pokaz())

    def showEvent(self, zdarzenie: QShowEvent) -> None:  # noqa: N802
        super().showEvent(zdarzenie)
        # Dane czytane przy KAŻDYM pokazaniu, nie tylko za pierwszym: właściciel mógł uzupełnić
        # dane na innym ekranie, a stara odmowa albo kwota zostałaby pod nowym stanem roku.
        self._pokaz()

    def odswiez(self) -> None:
        """Wołane przez `OknoGlowne._odswiez_dane` po starcie, zmianie roku i podmiotu. Ukryty
        ekran doczyta dane przy pokazaniu (`showEvent`)."""
        if self.isVisible():
            self._pokaz()

    # --- pobieranie danych ---

    def _rok_wybrany(self) -> int:
        return int(self._rok.value())

    def _pokaz(self) -> None:
        self._do_wczytania = False
        self._ustaw_zajety(True)
        rok = self._rok_wybrany()
        # Dane poprzedniego roku nie mogą zostać pod nowym: wydruk czyta `_danina`.
        self._danina = None
        self._panel_wydruku.wyczysc()
        self._oczekuje = {_POL_LISTA, _POL_DANINA}
        self._wyslij_za_rok(_POL_LISTA, polecenia.pobierz_informacje_pit11, rok)
        self._wyslij_za_rok(_POL_DANINA, polecenia.pobierz_dane_danina_solidarnosciowa, rok)

    def _wyslij_za_rok(self, id_polecenia: object, polecenie: Callable[..., Any], rok: int) -> None:
        # Zmiana roku w spinboxie nie podbija rewizji podmiotu, więc `przyjmij` przepuściłby odpowiedź za stary rok.
        # Rok zapisujemy przy wysłaniu i porównujemy przy odbiorze (`_odpowiedz_nieaktualna`).
        self._lata_zadan.setdefault(id_polecenia, deque()).append(rok)
        self._kontekst.wyslij(self._watek, id_polecenia, polecenie, rok)

    def _odpowiedz_nieaktualna(self, id_polecenia: object) -> bool:
        kolejka = self._lata_zadan.get(id_polecenia)
        if not kolejka:
            return False
        # Zdejmujemy rok najstarszego zlecenia nawet wtedy, gdy odpowiedź zaraz odrzucimy, żeby kolejka nie rozjechała się.
        return kolejka.popleft() != self._rok_wybrany()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Zlecenie z poprzedniego podmiotu odrzuca `przyjmij`; tu czyścimy stan, żeby
        # ekran nie pokazał danych tamtej firmy przed przyjściem odpowiedzi.
        self._zaslona.ukryj()
        self._informacje = ()
        self._danina = None
        self._tabela.setRowCount(0)
        self._werdykt_informacji.setText("")
        self._danina_tresc.setText("")
        self._przycisk_wydruk.setEnabled(False)
        self.odswiez()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        nieaktualna = self._odpowiedz_nieaktualna(id_polecenia)
        if not self._kontekst.przyjmij(id_polecenia) or nieaktualna:
            return
        if id_polecenia == _POL_LISTA:
            self._pokaz_informacje(wynik)  # type: ignore[arg-type]
            self._gotowe(id_polecenia)
        elif id_polecenia == _POL_DANINA:
            self._pokaz_danine(wynik)  # type: ignore[arg-type]
            self._gotowe(id_polecenia)
        elif id_polecenia == _POL_DODAJ:
            self._gotowe(id_polecenia)
            QMessageBox.information(
                self,
                "Informacja dodana",
                f"Zapisano informację od płatnika nr {wynik} za {self._rok_wybrany()}.",
            )
            self._pokaz()
        elif id_polecenia == _POL_USUN:
            self._gotowe(id_polecenia)
            self._pokaz()
        elif id_polecenia == _POL_WYDRUK:
            self._gotowe(id_polecenia)
            self._pokaz_wydruk(wynik)  # type: ignore[arg-type]

    def _pokaz_informacje(self, informacje: tuple[InformacjaPit, ...]) -> None:
        self._informacje = informacje
        self._tabela.setRowCount(len(informacje))
        for i, informacja in enumerate(informacje):
            wiersz = (
                f"{informacja.rodzaj_informacji}",
                informacja.platnik_nazwa,
                informacja.platnik_nip,
                informacja.zrodlo_nazwa,
                _kwota(informacja.przychod),
                _kwota(informacja.koszty_uzyskania),
                _kwota(informacja.dochod),
                _kwota(informacja.zaliczka),
                _kwota(informacja.skladki_spoleczne),
            )
            for kolumna, tekst in enumerate(wiersz):
                self._tabela.setItem(i, kolumna, QTableWidgetItem(tekst))
        if informacje:
            self._werdykt_informacji.setText("")
        else:
            self._werdykt_informacji.setText(polecenia.KOMUNIKAT_BRAK_PIT11.format(rok=self._rok_wybrany()))
        self._selekcja_zmieniona()

    def _pokaz_danine(self, dane: DaninaSolidarnosciowa) -> None:
        self._danina = dane
        # Pary, zdanie wyniku i zastrzeżenia składa `polecenia.opisz_danine` (ta sama
        # funkcja co strona i wydruk). Okno tylko układa je w tekst.
        opis = polecenia.opisz_danine(dane)
        linie = [f"{etykieta}: {napis}" for etykieta, napis in opis.pary]
        linie += ["", opis.rozstrzygniecie, "", "Czego ta liczba nie obejmuje:"]
        linie += [f"- {punkt}" for punkt in opis.zastrzezenia]
        self._danina_tresc.setText("\n".join(linie))

    def _pokaz_wydruk(self, sciezka: Path) -> None:
        # Plik wydruku leży na serwerze w trybie zdalnym: komunikat podaje nazwę, a panel ją pobiera.
        self._panel_wydruku.ustaw_pliki([str(sciezka)])
        plik = opis_pliku(sciezka, tryb_zdalny=self._watek.tryb_zdalny)
        QMessageBox.information(self, "Wydruk zapisany", f"Plik: {plik}")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        nieaktualna = self._odpowiedz_nieaktualna(id_polecenia)
        if not self._kontekst.przyjmij(id_polecenia) or nieaktualna:
            return
        self._gotowe(id_polecenia)
        pokaz_blad_domenowy(self, wyjatek)

    def _blad_daniny(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Odmowa programu (brak remanentu, profilu albo PIT-11) to stan roku: pokazujemy ją
        # pod wynikiem, bez okienka. Pozostałe błędy (połączenie, baza, błąd programu)
        # idą jak zwykle, do okienka.
        if not isinstance(wyjatek, polecenia.KLASY_ODMOWY_DANINY):
            self._blad(id_polecenia, wyjatek)
            return
        nieaktualna = self._odpowiedz_nieaktualna(id_polecenia)
        if not self._kontekst.przyjmij(id_polecenia) or nieaktualna:
            return
        self._danina = None
        self._gotowe(id_polecenia)
        self._danina_tresc.setText(f"Danina nie została policzona. {wyjatek}")

    # --- selekcja i stan przycisków ---

    def _zaznaczony(self) -> InformacjaPit | None:
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        numer = indeksy[0].row()
        if numer >= len(self._informacje):
            return None
        return self._informacje[numer]

    def _selekcja_zmieniona(self) -> None:
        self._przycisk_usun.setEnabled(self._zaznaczony() is not None and not self._w_toku)

    def _gotowe(self, id_polecenia: object) -> None:
        # Lista i danina idą równolegle: zasłona i przyciski wracają, gdy odpowiedziały obie.
        self._oczekuje.discard(id_polecenia)
        if not self._oczekuje:
            self._ustaw_zajety(False)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._w_toku = zajety
        self._przycisk_dodaj.setEnabled(not zajety)
        if zajety:
            self._przycisk_usun.setEnabled(False)
            self._przycisk_wydruk.setEnabled(False)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()
            self._selekcja_zmieniona()
            self._przycisk_wydruk.setEnabled(self._danina is not None)

    # --- akcje ---

    def _dodaj(self) -> None:
        dialog = _DodajInformacjeDialog(self._rok_wybrany(), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.zapisz_informacje_pit11,
            rok=self._rok_wybrany(),
            **dialog.wartosci(),
        )

    def _usun(self) -> None:
        informacja = self._zaznaczony()
        if informacja is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć informację?",
            f"Usunąć informację nr {informacja.id} od płatnika „{informacja.platnik_nazwa}”? "
            "Jej treść zostaje w dzienniku zdarzeń.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_USUN, polecenia.usun_informacje_pit11, informacja.id)

    def _wydruk(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_WYDRUK, polecenia.zapisz_wydruk_danina_solidarnosciowa, self._rok_wybrany()
        )
