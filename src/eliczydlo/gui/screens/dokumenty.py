"""Ekran „Rozliczenie miesiąca — Dokumenty", drugi
zbudowany po Kontroli (krok 3) — `_problemy_dokumenty` w `uslugi.
rozliczenie` zakłada `cel_nawigacji="Dokumenty"` dla dwóch swoich klas
problemów od dawna, zanim ten ekran istniał; ten plik jest tą drogą.

## Dwa stany, dwie akcje

Wcześniej sekcja „Dokumenty leżące" miała JEDNĄ akcję („Ustaw
datę…") dla KAŻDEGO leżącego dokumentu — bo `uslugi.rozliczenie.
_problemy_dokumenty` też miała jeden kod (`dokument_niezaksiegowany`) na
dwa różne fakty: „nie ma daty" i „ma datę, nie jest powiązany". Klikając
„Ustaw datę" na dokument z DRUGIEGO stanu, właściciel dostawał datę
zapisaną i blokadę wciąż na miejscu, bez śladu dlaczego —
`dokumenty.model.niezaksiegowane` filtruje WYŁĄCZNIE po `encja_typ IS
NULL`, więc samo ustawienie daty nigdy nie zdejmuje tej blokady, tylko
przenosi dokument do innego miesiąca (pełne uzasadnienie: `uslugi.
rozliczenie._problemy_dokumenty`, sekcja „Dwa kody, nie jeden").

Ekran pokazuje więc dziś kolumnę „Stan" (Brak daty / Brak powiązania) i
DWIE osobne akcje, każda włączona wyłącznie dla swojego stanu:
„Ustaw datę…" (istniejące od) i „Powiąż…" (nowe,, na `uslugi.
dokumenty.powiaz_z_encja`). Jeden przycisk na dwa stany byłby dokładnie
tym sklejonym komunikatem, który rozdzielił — więc nie ma tu
trzeciego, uniwersalnego przycisku „Napraw", tylko dwa, każdy z jedną,
uczciwą obietnicą.

`encja_typ` w oknie „Powiąż…" ma CZTERY wartości (CHECK migracji 0026):
`faktura_sprzedazy`/`faktura_zakupu`/`wyciag_bankowy`/`srodek_trwaly`.
Ostatnia jest tu szczególnie ważna — domyka jedynego dotąd czytelnika
bez pisarza w programie (`kpir.srodki_trwale.szczegoly_srodka`, pole
`dokumenty_powiazane`, czytające `dokumenty.model.po_encji(encja_typ=
"srodek_trwaly", ...)`, które bez tej akcji nigdy nie miało skąd dostać
wiersza).

## Trzy sekcje, nie jedna

Krok 3 (Kontrola) miał JEDNĄ tabelę problemów, bo żaden z nich nie miał
tu zamykalnej pętli — cała robota działa się na innych ekranach
(Faktury sprzedaży/zakupu). Krok 1 jest inny: trzy z jego klas problemów
MAJĄ dziś gotową, floor-ready funkcję usługową, która je naprawdę zamyka
(`uslugi.dokumenty.ustaw_date`; `powiaz_z_encja`;
`oznacz_duplikat`/`oznacz_nie_duplikat`) — więc ekran
daje im osobne, działające panele zamiast tylko je nazwać:

1. „Kontrola kroku 1" — dokładnie ten sam wzorzec co ekran Kontrola:
   `stan.kroki[0].problemy` w tabeli, bez mutacji. To jest widok
   BRAMKI: czy krok 1 blokuje zamknięcie/wysyłkę TEGO miesiąca. Od 
   dokumenty rodzaju `wyciag_bankowy`/`upo`/`inny` NIE generują tu
   żadnego problemu (`uslugi.dokumenty.RODZAJE_WYMAGAJACE_KSIEGOWANIA` = tylko
   `faktura_sprzedazy`/`faktura_zakupu`) —
   zmierzone, nie założone: `tests/test_uslugi_rozliczenie.py::
   test_dokument_rodzaju_bez_ksiegowania_nie_blokuje_zamkniecia` i
   `test_gui_dokumenty.py::test_bramka_krok1_pomija_dokument_rodzaju_
   niewymagajacego_ksiegowania` niżej dowodzą tego z dwóch stron —
   warstwy usług i tego ekranu.
2. „Dokumenty leżące bez księgowania" — rejestr NIEZALEŻNY od okresu
   (`uslugi.dokumenty.lezace_bez_ksiegowania` nie przyjmuje okresu:
   dokument bez daty należy do każdego miesiąca, filtrowanie go tu po
   dacie powtórzyłoby regułę `_problemy_dokumenty` drugi raz w GUI).
   Pokazuje WSZYSTKIE leżące dokumenty, każdego rodzaju — to jest
   rejestr, nie bramka; `wyciag_bankowy`/`upo`/`inny` mogą tu legalnie
   wisieć bez księgowania (bo go nigdy nie wymagają), po prostu nie
   blokują niczego w. Zaksięgowanie samo w sobie NIE ma tu
   adaptera: `uslugi.dokumenty` rejestruje i wiąże, ale samego
   księgowania (KPiR + rejestr VAT) dokonują `Faktury sprzedaży`/`Faktury
   zakupu` — ten ekran o tym mówi wprost w etykiecie kolumny, nie
   udaje przycisku, którego nie ma.
3. „Możliwe duplikaty (okres)" — CELOWO woła `uslugi.dokumenty.
   nierozstrzygniete_duplikaty_okresu`, NIE `mozliwe_duplikaty_okresu`:
   pierwsza odfiltrowuje pary już rozstrzygnięte, więc rozstrzygnięta tu
   para znika z listy po odświeżeniu — widoczny skutek kliknięcia.
   `uslugi.rozliczenie._problemy_dokumenty` wciąż woła
   `mozliwe_duplikaty_okresu` — niespójność
   między dwiema sekcjami TEGO ekranu, nie naprawione tutaj drugim
   zapytaniem: `stan.kroki[0].problemy` ma zostać jedynym źródłem
   prawdy o bramce, nawet gdy dziś jest niedokładne.

Czwarta sekcja, poza okresem: rejestr umów i polis. Nie zależy od "Pokaż", bo umowa obowiązuje
ponad miesiącami. Okno dodaje i zamyka umowę tymi samymi adapterami co `umowy dodaj` i `umowy zamknij`;
zamknięcie idzie po numerze z listy, a skan jest opcjonalny.

Piąta sekcja, też poza okresem: dokumenty już powiązane z encją („Powiązane”). Błędne wskazanie
cofa się tu przyciskiem „Odwiąż…” po potwierdzeniu z numerem dokumentu i nazwą encji. To ta sama
    usługa co CLI `dokumenty odwiaz` i strona; odmowa usługi pokazuje komunikat i odblokowuje ekran."""

from __future__ import annotations

from datetime import date
import re
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.dokumenty.model import Dokument
from eliczydlo.dokumenty.umowy import RODZAJE as RODZAJE_UMOW
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.formularz_zapisu import FormularzZapisu, Pole
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import PlikZLaptopa
from eliczydlo.uslugi.dokumenty import (
    DokumentPowiazany,
    EncjaDoPowiazania,
    ListaEncjiDoPowiazania,
    PorownanieDuplikatu,
    sprawdz_okres_miesiaca,
)
from eliczydlo.uslugi.historia import opis_encji
from eliczydlo.uslugi.rozliczenie import Problem, StanRozliczenia

_POL_STAN = "dokumenty_stan"
_POL_LEZACE = "dokumenty_lezace"
_POL_DUPLIKATY = "dokumenty_duplikaty"
_POL_USTAW_DATE = "dokumenty_ustaw_date"
_POL_POWIAZ = "dokumenty_powiaz"
_POL_ENCJE = "dokumenty_encje_do_powiazania"
_POL_POROWNAJ = "dokumenty_porownaj"
_POL_OZNACZ_DUP = "dokumenty_oznacz_duplikat"
_POL_OZNACZ_NIE_DUP = "dokumenty_oznacz_nie_duplikat"
_POL_TEKA = "dokumenty_teka"
_POL_UMOWY = "dokumenty_umowy"
_POL_UMOWA_DODAJ = "dokumenty_umowa_dodaj"
_POL_UMOWA_ZAMKNIJ = "dokumenty_umowa_zamknij"
_POL_POWIAZANE = "dokumenty_powiazane"
_POL_ODWIAZ = "dokumenty_odwiaz"

_KOLUMNY_PROBLEMOW = ("Priorytet", "Nr dokumentu", "Problem", "Działanie")
_KOLUMNY_LEZACE = ("Stan", "Rodzaj", "Numer", "Kontrahent NIP", "Data dokumentu")
_KOLUMNY_DUPLIKATY = ("Dokument A", "Dokument B", "Kontrahent / numer", "Powód")
_KOLUMNY_UMOW = ("Id", "Rodzaj", "Nazwa", "Kontrahent", "Numer", "Wygasa", "Stan")
_KOLUMNY_POWIAZANE = ("Id dokumentu", "Rodzaj", "Numer", "Data dokumentu", "Encja")
_INDEKS_ENCJI_POWIAZANEGO = 4
_WYBORY_RODZAJU_UMOWY: tuple[tuple[str, str], ...] = tuple((rodzaj, rodzaj) for rodzaj in RODZAJE_UMOW)
_WYBORY_TAK_NIE: tuple[tuple[str, str], ...] = (("tak", "tak"), ("nie", "nie"))
_POLA_UMOWY = (
    Pole("rodzaj", "Rodzaj", wybory=_WYBORY_RODZAJU_UMOWY),
    Pole("nazwa", "Nazwa", "czego dotyczy, np. OC działalności"),
    Pole("bezterminowa", "Bezterminowa", wybory=_WYBORY_TAK_NIE),
    Pole(
        "wygasa",
        "Ostatni dzień obowiązywania",
        "RRRR-MM-DD, puste wyłącznie przy umowie bezterminowej",
        opcjonalne=True,
    ),
    Pole("kontrahent", "Kontrahent", opcjonalne=True),
    Pole("numer", "Numer", opcjonalne=True),
    Pole("uwagi", "Uwagi", opcjonalne=True),
)
_FILTR_SKANU = "Skan (*.pdf *.jpg *.jpeg *.png *.tif *.tiff)"

#: Cztery typy, które wolno wiązać ręcznie (wartość zapisywana, etykieta
#: w oknie „Powiąż…"). CHECK migracji 0047 zna też `wplata` i `umowa`, ale
#: te dwa wiąże wyłącznie wpis (`podatki wplata dodaj --plik`, `umowy dodaj
#: --plik`) — `uslugi.dokumenty.powiaz_z_encja` odmawia ich ręcznego
#: powiązania. `srodek_trwaly` jest tu tak samo pełnoprawna jak pozostałe —
#: to ona domyka czytelnika bez pisarza opisanego w module docstring.
_TYPY_ENCJI: tuple[tuple[str, str], ...] = (
    ("faktura_sprzedazy", "Faktura sprzedaży"),
    ("faktura_zakupu", "Faktura zakupu"),
    ("wyciag_bankowy", "Wyciąg bankowy"),
    ("srodek_trwaly", "Środek trwały"),
)


def _kwota_encji(encja: EncjaDoPowiazania) -> str:
    """Kwota encji z jej walutą: `zł` dla PLN, kod ISO dla obcej waluty. Bez znanej waluty sama liczba, bo
    `zł` byłby zgadywaniem (pozycja wyciągu nie niesie waluty w tym zapytaniu)."""
    if encja.kwota is None:
        return ""
    liczba = formatuj_kwote(encja.kwota)
    if encja.waluta is None:
        return liczba
    return f"{liczba} zł" if encja.waluta == "PLN" else f"{liczba} {encja.waluta}"


def _opis_encji(dokument: DokumentPowiazany) -> str:
    opis = f"{opis_encji(dokument.encja_typ)} nr {dokument.encja_id}"
    return f"{opis} ({dokument.encja_nazwa})" if dokument.encja_nazwa else opis


class _ModelPowiazanych(QAbstractTableModel):
    """Lista powiązanych dokumentów tylko do odczytu. Tekst komórki liczy się dopiero, gdy widok ją rysuje,
    więc historia z tysiącami dokumentów nie zamraża okna przy pokazaniu okresu."""

    def __init__(self) -> None:
        super().__init__()
        self._wiersze: tuple[DokumentPowiazany, ...] = ()

    def ustaw_wiersze(self, wiersze: tuple[DokumentPowiazany, ...]) -> None:
        self.beginResetModel()
        self._wiersze = wiersze
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self._wiersze)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(_KOLUMNY_POWIAZANE)

    def headerData(self, sekcja, orientacja, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientacja == Qt.Orientation.Horizontal and rola == Qt.ItemDataRole.DisplayRole:
            return _KOLUMNY_POWIAZANE[sekcja]
        return None

    def data(self, index: QModelIndex | QPersistentModelIndex, rola=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if not index.isValid() or rola != Qt.ItemDataRole.DisplayRole:
            return None
        dokument = self._wiersze[index.row()]
        kolumna = index.column()
        if kolumna == _INDEKS_ENCJI_POWIAZANEGO:
            return _opis_encji(dokument)
        return (str(dokument.dokument_id), dokument.rodzaj, dokument.numer, dokument.data)[kolumna]


def _opis_dokumentu(dokument: Dokument) -> str:
    czesci = [f"#{dokument.id}", dokument.rodzaj]
    if dokument.numer_dokumentu:
        czesci.append(dokument.numer_dokumentu)
    return ", ".join(czesci)


def _stan_dokumentu_lezacego(dokument: Dokument) -> str:
    """Dokładnie te same dwa stany, które rozróżnia `uslugi.rozliczenie.
    _problemy_dokumenty` (kody `dokument_bez_daty`/`dokument_niepowiazany`)
    — każdy wiersz tabeli „Leżące" jest ZAWSZE w jednym z nich, bo lista
    sama w sobie jest już przefiltrowana do `encja_typ IS NULL`
    (`dokumenty.model.niezaksiegowane`)."""
    return "Brak daty" if not dokument.data_dokumentu else "Brak powiązania"


class _UstawDateDialog(QDialog):
    """Data dokumentu wybiera człowiek (reguła 5): pole startuje puste i nie podstawia dzisiejszej daty.
    Dokument, który już ma datę, dostaje ją jako wartość początkową. `ustaw_date` samo odmawia dla
    dokumentu już zaksięgowanego i dla daty (starej lub nowej) w miesiącu zamkniętym; ten dialog nie
    powtarza tych warunków, tylko zbiera wartość i oddaje błąd domenowy w razie odmowy."""

    def __init__(self, dokument: Dokument, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Ustaw datę — {_opis_dokumentu(dokument)}")
        self._data = PoleDatyBezWartosciPoczatkowej()
        if dokument.data_dokumentu:
            poczatkowa = QDate.fromString(dokument.data_dokumentu, "yyyy-MM-dd")
            if poczatkowa.isValid():
                self._data.setDate(poczatkowa)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Data dokumentu:", self._data)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._zatwierdz)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _zatwierdz(self) -> None:
        if self._data.wartosc() is None:
            QMessageBox.warning(
                self, "Brak daty", "Wybierz datę dokumentu. Program nie podstawia dzisiejszej daty."
            )
            return
        self.accept()

    def data_dokumentu(self) -> str | None:
        wartosc = self._data.wartosc()
        return None if wartosc is None else wartosc.isoformat()


class _PowiazDialog(QDialog):
    """Okno akcji „Powiąż…" — dokument MA już datę, ale nie jest zaksięgowany
    (`dokument_niepowiazany`).

    Najpierw rodzaj encji (bez wartości z góry), potem jedna encja z listy: numer, kontrahent,
    data i kwota z jej własnej tabeli. Id nie wpisuje się z ręki, więc literówka nie wiąże cicho
    innego wiersza. Nic nie jest zaznaczone na start, a „Powiąż…” działa dopiero po zaznaczeniu.
    Przed zapisem pytanie. Błędne powiązanie zdejmuje się potem w sekcji „Powiązane” przyciskiem „Odwiąż…”.
    Listę ładuje okno przez
    `zadaj_liste(encja_typ, rodzaj_dokumentu)`, a wynik wraca przez `ustaw_encje`."""

    def __init__(
        self, dokument: Dokument, zadaj_liste: Callable[[str, str], None], parent=None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Powiąż — {_opis_dokumentu(dokument)}")
        self._dokument = dokument
        self._zadaj_liste = zadaj_liste
        self._encje: tuple[EncjaDoPowiazania, ...] = ()

        self._typ = QComboBox()
        self._typ.addItem("— wybierz rodzaj encji —", userData="")
        for wartosc, etykieta in _TYPY_ENCJI:
            self._typ.addItem(etykieta, userData=wartosc)
        self._typ.currentIndexChanged.connect(self._zmieniono_typ)

        self._stan = QLabel("Wybierz rodzaj encji, żeby zobaczyć listę.")
        self._stan.setWordWrap(True)

        self._tabela = QTableWidget(0, 5)
        self._tabela.setHorizontalHeaderLabels(["Id", "Numer", "Kontrahent", "Data", "Kwota"])
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela.itemSelectionChanged.connect(self._zmieniono_wybor)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Powiąż…")
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self._ok = przyciski.button(QDialogButtonBox.StandardButton.Ok)
        przyciski.accepted.connect(self._potwierdz)
        przyciski.rejected.connect(self.reject)

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Rodzaj encji:", self._typ)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(self._stan)
        uklad.addWidget(self._tabela)
        uklad.addWidget(przyciski)

    def encja_typ(self) -> str:
        return str(self._typ.currentData())

    def encja_id(self) -> int:
        wybrana = self._wybrana()
        assert wybrana is not None, "encja_id przy braku zaznaczenia: okno nie powinno się zamknąć z Powiąż…"
        return wybrana.encja_id

    def ustaw_encje(self, lista: ListaEncjiDoPowiazania) -> None:
        """Wypełnia tabelę wynikiem odczytu. Zaznaczenia nie ustawia: wybór zawsze robi człowiek.

        Wynik dla innego rodzaju encji albo innego rodzaju dokumentu (odpowiedź na zapytanie wysłane przed
        zmianą wyboru) jest odrzucany, żeby lista nie pokazała encji starego rodzaju pod nowym wyborem."""
        if lista.encja_typ != self.encja_typ() or lista.rodzaj_dokumentu != self._dokument.rodzaj:
            return
        self._encje = lista.pozycje
        self._tabela.setRowCount(len(self._encje))
        for wiersz, encja in enumerate(self._encje):
            kwota = _kwota_encji(encja)
            for kolumna, tekst in enumerate((str(encja.encja_id), encja.numer, encja.kontrahent, encja.data, kwota)):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._tabela.clearSelection()
        self._ok.setEnabled(False)
        if not self._encje:
            self._stan.setText(
                "Brak encji tego rodzaju do wyboru. Rodzaj musi pasować do dokumentu, a encja musi istnieć."
            )
        elif lista.ucieta:
            self._stan.setText(
                f"Pokazano {len(self._encje)} z {lista.razem} encji tego rodzaju: lista jest ucięta. "
                "Najnowsze pozycje są na górze."
            )
        else:
            self._stan.setText(f"Wybierz encję z listy ({len(self._encje)}).")

    def pokaz_blad_listy(self) -> None:
        self._encje = ()
        self._tabela.setRowCount(0)
        self._ok.setEnabled(False)
        self._stan.setText("Nie udało się wczytać listy encji. Zmień rodzaj, żeby spróbować ponownie.")

    def _zmieniono_typ(self) -> None:
        self._encje = ()
        self._tabela.setRowCount(0)
        self._ok.setEnabled(False)
        typ = self.encja_typ()
        if not typ:
            self._stan.setText("Wybierz rodzaj encji, żeby zobaczyć listę.")
            return
        self._stan.setText("Ładowanie listy…")
        self._zadaj_liste(typ, self._dokument.rodzaj)

    def _zmieniono_wybor(self) -> None:
        self._ok.setEnabled(self._wybrana() is not None)

    def _wybrana(self) -> EncjaDoPowiazania | None:
        wiersze = self._tabela.selectionModel().selectedRows()
        if not wiersze or wiersze[0].row() >= len(self._encje):
            return None
        return self._encje[wiersze[0].row()]

    def _potwierdz(self) -> None:
        wybrana = self._wybrana()
        if wybrana is None:
            return
        pytanie = QMessageBox(
            QMessageBox.Icon.Question,
            "Powiązać dokument?",
            f"{_opis_dokumentu(self._dokument)} zostanie powiązany z encją "
            f"{self.encja_typ()} #{wybrana.encja_id} ({wybrana.numer}, {wybrana.kontrahent}, "
            f"{wybrana.data}). Błędne powiązanie zdejmie się potem w sekcji „Powiązane” przyciskiem „Odwiąż…”, "
            "o ile zapis w księgach nie stoi na tym dokumencie.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            self,
        )
        pytanie.setDefaultButton(QMessageBox.StandardButton.No)
        if pytanie.exec() != QMessageBox.StandardButton.Yes:
            return
        self.accept()


class _PotwierdzDuplikatDialog(QDialog):
    """Ten sam wzorzec co `zamkniecia._PotwierdzZamkniecieMiesiacaDialog`
: ostrzeżenie widoczne cały czas w treści okna — nie drugie,
    zagnieżdżone „czy na pewno" — przycisk nazwany czynnością, domyślny
    fokus na Anuluj. `uslugi.dokumenty.oznacz_duplikat` NIE kasuje ani
    nie zmienia żadnego z dwóch wierszy `dokument`. Werdykt zdejmuje z
    bramki kroku 1 kopię, której para jest zaksięgowana, ale NIE wyklucza
    jej z księgowania, a okno nie ma ekranu, który by go cofał (cofa go
    dopiero `dokumenty nie-duplikat` z CLI, bo zapis nadpisuje werdykt)."""

    def __init__(
        self, dokument_a: Dokument, dokument_b: Dokument, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Oznacz jako duplikat")

        ostrzezenie = QLabel(
            "<b>Oznaczenie jako duplikat zostaje zapisane w dzienniku.</b><br>"
            f"{_opis_dokumentu(dokument_a)} i {_opis_dokumentu(dokument_b)} to to samo zdarzenie "
            "gospodarcze policzone dwa razy. Dokumenty się nie zmieniają. Jeżeli jeden z nich jest już "
            "w księdze, drugi, leżący bez księgowania, przestaje blokować zamknięcie miesiąca, ale program "
            "nie blokuje jego zaksięgowania: nie księguj go drugi raz. Okno nie cofa tego rozstrzygnięcia; "
            "zmienić je może tylko polecenie `dokumenty nie-duplikat`."
        )
        ostrzezenie.setWordWrap(True)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Oznacz jako duplikat")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        przyciski.button(QDialogButtonBox.StandardButton.Cancel).setFocus()
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(ostrzezenie)
        uklad.addWidget(przyciski)


#: Etykiety pól porównania duplikatu. Klucze to nazwy z `uslugi.dokumenty._POLA_POROWNANIA_DUPLIKATU`.
_ETYKIETY_POL_DUPLIKATU: dict[str, str] = {
    "rodzaj": "Rodzaj",
    "numer_dokumentu": "Numer dokumentu",
    "nr_ksef": "Numer KSeF",
    "kontrahent_nip": "NIP kontrahenta",
    "data_dokumentu": "Data dokumentu",
    "kwota_brutto": "Kwota brutto (zł)",
    "zrodlo": "Źródło",
}


def _tekst_pola(wartosc: str | None) -> str:
    return "—" if wartosc is None or wartosc == "" else wartosc


class _PorownanieDialog(QDialog):
    """Wartości każdego pola obu dokumentów obok siebie. Najpierw pola różne, potem zgodne: właściciel
    rozstrzyga po tym, czym dokumenty się różnią, a nie po samych identyfikatorach."""

    def __init__(self, porownanie: PorownanieDuplikatu, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Porównanie dokumentów")
        pola = (*porownanie.roznice, *porownanie.zgodne_pola)

        self._tabela = QTableWidget(len(pola), 4)
        self._tabela.setHorizontalHeaderLabels(
            ["Pole", _opis_dokumentu(porownanie.dokument_a), _opis_dokumentu(porownanie.dokument_b), "Zgodne"]
        )
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for wiersz, pole in enumerate(pola):
            wartosci = (
                _ETYKIETY_POL_DUPLIKATU[pole],
                _tekst_pola(getattr(porownanie.dokument_a, pole)),
                _tekst_pola(getattr(porownanie.dokument_b, pole)),
                "tak" if pole in porownanie.zgodne_pola else "nie",
            )
            for kolumna, tekst in enumerate(wartosci):
                self._tabela.setItem(wiersz, kolumna, QTableWidgetItem(tekst))

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._tabela)
        uklad.addWidget(przyciski)


class _DodajUmoweDialog(FormularzZapisu):
    """Umowa albo polisa: pola rejestru i opcjonalny skan z dysku. Usługa dostaje ścieżkę, a zdalne
    okno wysyła skan bajtami (`zdalne.ArgumentPlikowy` przy `dodaj_umowe`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Dodaj umowę albo polisę", _POLA_UMOWY, parent)
        self._plik: Path | None = None
        self._etykieta_skanu = QLabel("Skan: brak")
        przycisk_skanu = QPushButton("Wybierz skan…")
        przycisk_skanu.clicked.connect(self._wybierz_skan)
        wiersz_skanu = QHBoxLayout()
        wiersz_skanu.addWidget(self._etykieta_skanu)
        wiersz_skanu.addWidget(przycisk_skanu)
        uklad = self.layout()
        assert isinstance(uklad, QVBoxLayout)
        # Skan wchodzi przed rzędem przycisków, który dokłada `FormularzZapisu`.
        uklad.insertLayout(uklad.count() - 1, wiersz_skanu)

    def plik(self) -> Path | None:
        return self._plik

    def _wybierz_skan(self) -> None:
        sciezka, _ = QFileDialog.getOpenFileName(self, "Skan umowy albo polisy", "", _FILTR_SKANU)
        if sciezka:
            self._plik = Path(sciezka)
            self._etykieta_skanu.setText(f"Skan: {self._plik.name}")


class EkranDokumenty(QWidget):
    #: Okno akcji "Powiąż", otwarte w czasie `exec()`; wynik listy encji wraca do niego przez `_wynik_gotowy`.
    _dialog_powiazania: _PowiazDialog | None = None

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan: StanRozliczenia | None = None
        self._lezace: list[Dokument] = []
        self._duplikaty: list[tuple[Dokument, Dokument]] = []
        self._powiazane: tuple[DokumentPowiazany, ...] = ()

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` — stopień/grubość/kolor mają brać się
        # ze `styl.qss`, nie z domyślnej skali HTML Qt.
        self._naglowek = naglowek_ekranu(
            "Rozliczenie miesiąca — Dokumenty (krok 1 z 7)"
        )

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)
        self._przycisk_teka = QPushButton("Teka dla księgowej…")
        self._przycisk_teka.setToolTip(
            "Składa ZIP bieżącego okresu (faktury PDF+XML, rejestry VAT, "
            "wygenerowany JPK_V7M) do dane/eksport i oddaje go do "
            "przekazania księgowej. Zbiera dowody, niczego nie generuje "
            "i niczego nie wysyła."
        )
        self._przycisk_teka.clicked.connect(self._teka)
        # W trybie zdalnym ZIP leży na serwerze: panel pobiera go i otwiera, jak w innych ekranach.
        self._panel_teki = PanelPlikowSerwera(watek, self, nazwa_rodzaju="teka dla księgowej")

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addWidget(self._przycisk_teka)
        pasek_okres.addStretch()

        # ---: bramka kroku 1 (informacyjna, bez mutacji) ---
        self._tabela_problemow = QTableWidget(0, len(_KOLUMNY_PROBLEMOW))
        self._tabela_problemow.setHorizontalHeaderLabels(_KOLUMNY_PROBLEMOW)
        # Wygląd wspólny dla KAŻDEJ tabeli programu — patrz
        # `powloka.zastosuj_wyglad_tabeli`. Wołane PRZED nadaniem trybów
        # zmiany szerokości poszczególnym kolumnom, bo ustawia domyślny
        # tryb dla całego nagłówka; kolumny niżej go nadpisują.
        zastosuj_wyglad_tabeli(self._tabela_problemow)
        self._tabela_problemow.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_problemow = self._tabela_problemow.horizontalHeader()
        naglowek_problemow.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_problemow.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_problemow.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_problemow.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._werdykt = QLabel()
        self._werdykt.setWordWrap(True)

        karta_bramka = Karta("Kontrola kroku 1")
        karta_bramka.dodaj(self._tabela_problemow)
        karta_bramka.dodaj(self._werdykt)

        # ---: dokumenty leżące (rejestr, bez filtra okresu) ---
        self._tabela_lezace = QTableWidget(0, len(_KOLUMNY_LEZACE))
        self._tabela_lezace.setHorizontalHeaderLabels(_KOLUMNY_LEZACE)
        zastosuj_wyglad_tabeli(self._tabela_lezace)
        naglowek_lezace = self._tabela_lezace.horizontalHeader()
        naglowek_lezace.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_lezace.selectionModel().selectionChanged.connect(
            self._selekcja_lezace_zmieniona
        )
        self._przycisk_ustaw_date = QPushButton("Ustaw datę…")
        self._przycisk_ustaw_date.setEnabled(False)
        self._przycisk_ustaw_date.clicked.connect(self._ustaw_date)
        self._przycisk_powiaz = QPushButton("Powiąż…")
        self._przycisk_powiaz.setEnabled(False)
        self._przycisk_powiaz.clicked.connect(self._powiaz)
        self._etykieta_lezace = QLabel()
        self._etykieta_lezace.setWordWrap(True)

        karta_lezace = Karta(
            "Dokumenty leżące bez księgowania (rejestr, nie tylko ten okres)"
        )
        karta_lezace.dodaj(self._tabela_lezace)
        karta_lezace.dodaj(self._etykieta_lezace)
        pasek_lezace = QHBoxLayout()
        pasek_lezace.addWidget(self._przycisk_ustaw_date)
        pasek_lezace.addWidget(self._przycisk_powiaz)
        pasek_lezace.addStretch()
        pasek_lezace.addWidget(
            QLabel(
                "Zaksięgowanie faktury dzieje się na ekranie „Faktury sprzedaży”/"
                "„Faktury zakupu”, nie tutaj."
            )
        )
        karta_lezace.uklad.addLayout(pasek_lezace)

        # ---: możliwe duplikaty okresu (nierozstrzygnięte) ---
        self._tabela_duplikaty = QTableWidget(0, len(_KOLUMNY_DUPLIKATY))
        self._tabela_duplikaty.setHorizontalHeaderLabels(_KOLUMNY_DUPLIKATY)
        zastosuj_wyglad_tabeli(self._tabela_duplikaty)
        self._tabela_duplikaty.selectionModel().selectionChanged.connect(
            self._selekcja_duplikaty_zmieniona
        )
        self._przycisk_porownaj = QPushButton("Porównaj…")
        self._przycisk_porownaj.setEnabled(False)
        self._przycisk_porownaj.clicked.connect(self._porownaj)
        self._przycisk_to_duplikat = QPushButton("To duplikat")
        self._przycisk_to_duplikat.setEnabled(False)
        self._przycisk_to_duplikat.clicked.connect(self._oznacz_duplikat)
        self._przycisk_to_rozne = QPushButton("To różne dokumenty")
        self._przycisk_to_rozne.setEnabled(False)
        self._przycisk_to_rozne.clicked.connect(self._oznacz_rozne)
        self._etykieta_duplikaty = QLabel()
        self._etykieta_duplikaty.setWordWrap(True)

        karta_duplikaty = Karta("Możliwe duplikaty (okres, nierozstrzygnięte)")
        karta_duplikaty.dodaj(self._tabela_duplikaty)
        karta_duplikaty.dodaj(self._etykieta_duplikaty)
        pasek_duplikaty = QHBoxLayout()
        pasek_duplikaty.addWidget(self._przycisk_porownaj)
        pasek_duplikaty.addWidget(self._przycisk_to_duplikat)
        pasek_duplikaty.addWidget(self._przycisk_to_rozne)
        pasek_duplikaty.addStretch()
        karta_duplikaty.uklad.addLayout(pasek_duplikaty)

        # --- dokumenty już powiązane z encją: tu zdejmuje się błędne powiązanie (poza okresem, jak rejestr umów) ---
        self._model_powiazane = _ModelPowiazanych()
        self._tabela_powiazane = QTableView()
        self._tabela_powiazane.setModel(self._model_powiazane)
        zastosuj_wyglad_tabeli(self._tabela_powiazane)
        self._tabela_powiazane.selectionModel().selectionChanged.connect(
            self._selekcja_powiazane_zmieniona
        )
        self._przycisk_odwiaz = QPushButton("Odwiąż…")
        self._przycisk_odwiaz.setEnabled(False)
        self._przycisk_odwiaz.clicked.connect(self._odwiaz)
        self._etykieta_powiazane = QLabel()
        self._etykieta_powiazane.setWordWrap(True)

        karta_powiazane = Karta("Dokumenty powiązane z encjami (błędne wskazanie cofa się tutaj)")
        karta_powiazane.dodaj(self._tabela_powiazane)
        karta_powiazane.dodaj(self._etykieta_powiazane)
        pasek_powiazane = QHBoxLayout()
        pasek_powiazane.addWidget(self._przycisk_odwiaz)
        pasek_powiazane.addStretch()
        karta_powiazane.uklad.addLayout(pasek_powiazane)

        # --- rejestr umów i polis: poza okresem, czytany przy pierwszym pokazaniu ekranu ---
        self._umowy: tuple = ()
        self._umowy_wczytane = False
        self._tabela_umow = QTableWidget(0, len(_KOLUMNY_UMOW))
        self._tabela_umow.setHorizontalHeaderLabels(_KOLUMNY_UMOW)
        zastosuj_wyglad_tabeli(self._tabela_umow)
        self._przycisk_umowa_dodaj = QPushButton("Dodaj umowę…")
        self._przycisk_umowa_dodaj.clicked.connect(self._dodaj_umowe)
        self._przycisk_umowa_zamknij = QPushButton("Zamknij umowę…")
        self._przycisk_umowa_zamknij.setEnabled(False)
        self._przycisk_umowa_zamknij.clicked.connect(self._zamknij_umowe)
        self._przycisk_umowy_odswiez = QPushButton("Odśwież umowy")
        self._przycisk_umowy_odswiez.clicked.connect(self._odswiez_umowy)
        self._etykieta_umow = QLabel()
        self._etykieta_umow.setWordWrap(True)
        self._tabela_umow.selectionModel().selectionChanged.connect(
            self._selekcja_umow_zmieniona
        )

        karta_umowy = Karta("Rejestr umów i polis (nie tylko ten okres)")
        karta_umowy.dodaj(self._tabela_umow)
        karta_umowy.dodaj(self._etykieta_umow)
        pasek_umowy = QHBoxLayout()
        pasek_umowy.addWidget(self._przycisk_umowa_dodaj)
        pasek_umowy.addWidget(self._przycisk_umowa_zamknij)
        pasek_umowy.addStretch()
        pasek_umowy.addWidget(self._przycisk_umowy_odswiez)
        karta_umowy.uklad.addLayout(pasek_umowy)

        # --- stan 3: pusto, dopóki właściciel nie poda okresu i nie
        # kliknie „Pokaż" — wzorzec
        # 1:1 z `platnosci_miesiaca.py`, jedynym ekranem, który już
        # przeszedł tę bramkę.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Dokumenty”.",
            "To nie jest pusta tabela. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć kontrolę kroku 1, dokumenty "
            "leżące bez księgowania i możliwe duplikaty tego okresu.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._panel_teki)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(karta_bramka)
        uklad.addWidget(karta_lezace)
        uklad.addWidget(karta_duplikaty)
        uklad.addWidget(karta_powiazane)
        uklad.addWidget(karta_umowy)

        # Rodzic jest `self` (żyje tak długo, jak ekran) — patrz pułapka
        # opisana przy `NakladkaZajetosci` w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_STAN,
            _POL_LEZACE,
            _POL_DUPLIKATY,
            _POL_USTAW_DATE,
            _POL_POWIAZ,
            _POL_ENCJE,
            _POL_POROWNAJ,
            _POL_OZNACZ_DUP,
            _POL_OZNACZ_NIE_DUP,
            _POL_TEKA,
            _POL_UMOWY,
            _POL_UMOWA_DODAJ,
            _POL_UMOWA_ZAMKNIJ,
            _POL_POWIAZANE,
            _POL_ODWIAZ,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        self._karty_wynikow = (karta_bramka, karta_lezace, karta_duplikaty, karta_powiazane)
        self._pokazano_wyniki(False)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        for karta in self._karty_wynikow:
            karta.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`."""
        self._pole_okres.setText(okres)

    def odswiez(self) -> None:
        if self._pole_okres.text().strip():
            self._pokaz()

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        try:
            sprawdz_okres_miesiaca(okres)
        except NieprawidloweDaneError as blad:
            # Zły zapis nie zakłada zasłony ani pustych wyników, które wyglądałyby jak brak nieprawidłowości.
            pokaz_blad_domenowy(self, blad)
            return
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_STAN, polecenia.pobierz_stan_rozliczenia_miesiaca, okres
        )
        self._kontekst.wyslij(
            self._watek, _POL_LEZACE, polecenia.pobierz_dokumenty_lezace
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_DUPLIKATY,
            polecenia.pobierz_nierozstrzygniete_duplikaty_okresu,
            okres,
        )
        self._kontekst.wyslij(self._watek, _POL_POWIAZANE, polecenia.pobierz_dokumenty_powiazane)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._stan = None
        self._lezace = []
        self._duplikaty = []
        self._powiazane = ()
        self._tabela_problemow.setRowCount(0)
        self._tabela_lezace.setRowCount(0)
        self._tabela_duplikaty.setRowCount(0)
        self._model_powiazane.ustaw_wiersze(())
        self._etykieta_powiazane.setText("")
        self._tabela_umow.setRowCount(0)
        self._umowy = ()
        self._umowy_wczytane = False
        self._etykieta_umow.setText("")
        self._werdykt.setText("")
        self._etykieta_lezace.setText("")
        self._etykieta_duplikaty.setText("")
        self._pokazano_wyniki(False)
        # zlecenie w locie w chwili przełączenia podmiotu
        # (`_ustaw_zajety(True)` podniosła `_zaslona`) nigdy nie wróci do
        # TEGO ekranu — `_kontekst.przyjmij` odrzuci jego wynik jako
        # zaległy z opuszczonego podmiotu, więc `_ustaw_zajety(False)` z
        # `_wynik_gotowy`/`_blad` się nie wykona. Bez jawnego `ukryj`
        # tutaj zasłona zostaje NA STAŁE — właściciel widzi „Wczytywanie
        # danych…” nad ekranem, który już dawno przestał czekać. Wzorzec:
        # `ksiegi_dziennik.py._podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_STAN:
            self._ustaw_zajety(False)
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LEZACE:
            self._ustaw_zajety(False)
            self._pokaz_lezace(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DUPLIKATY:
            self._ustaw_zajety(False)
            self._pokaz_duplikaty(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ENCJE:
            if self._dialog_powiazania is not None:
                self._dialog_powiazania.ustaw_encje(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (_POL_USTAW_DATE, _POL_POWIAZ):
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_POROWNAJ:
            self._ustaw_zajety(False)
            self._pokaz_porownanie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_POWIAZANE:
            self._ustaw_zajety(False)
            self._pokaz_powiazane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ODWIAZ:
            # Po odwiązaniu lista i stan okresu czytają się od nowa: dokument wraca do leżących.
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia in (_POL_OZNACZ_DUP, _POL_OZNACZ_NIE_DUP):
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_TEKA:
            self._ustaw_zajety(False)
            self._pokaz_wynik_teki(wynik)
        elif id_polecenia == _POL_UMOWY:
            self._pokaz_umowy(wynik)
        elif id_polecenia == _POL_UMOWA_DODAJ:
            self._ustaw_zajety(False)
            self._pokaz_dodanie_umowy(wynik)
            self._odswiez_umowy()
        elif id_polecenia == _POL_UMOWA_ZAMKNIJ:
            self._ustaw_zajety(False)
            self._pokaz_zamkniecie_umowy(wynik)
            self._odswiez_umowy()

    def _pokaz_stan(self, stan: StanRozliczenia) -> None:
        self._stan = stan
        problemy: tuple[Problem, ...] = stan.kroki[0].problemy
        self._tabela_problemow.setRowCount(len(problemy))
        for wiersz, problem in enumerate(problemy):
            self._tabela_problemow.setItem(
                wiersz, 0, QTableWidgetItem(problem.priorytet)
            )
            self._tabela_problemow.setItem(
                wiersz, 1, QTableWidgetItem(problem.numer_dokumentu)
            )
            self._tabela_problemow.setItem(wiersz, 2, QTableWidgetItem(problem.opis))
            self._tabela_problemow.setItem(
                wiersz,
                3,
                QTableWidgetItem(f"{problem.etykieta_akcji} ({problem.cel_nawigacji})"),
            )

        if not problemy:
            self._werdykt.setText(f"Krok 1 nie znalazł nieprawidłowości w {stan.okres}.")
        else:
            self._werdykt.setText(
                f"Rozwiąż {len(problemy)} "
                + ("problem" if len(problemy) == 1 else "problemy" if len(problemy) < 5 else "problemów")
                + f" kroku 1, aby móc zamknąć {stan.okres}."
            )

    def _pokaz_lezace(self, lezace: list[Dokument]) -> None:
        self._lezace = lezace
        self._tabela_lezace.setRowCount(len(lezace))
        for wiersz, dokument in enumerate(lezace):
            self._tabela_lezace.setItem(
                wiersz, 0, QTableWidgetItem(_stan_dokumentu_lezacego(dokument))
            )
            self._tabela_lezace.setItem(wiersz, 1, QTableWidgetItem(dokument.rodzaj))
            self._tabela_lezace.setItem(
                wiersz, 2, QTableWidgetItem(dokument.numer_dokumentu or "")
            )
            self._tabela_lezace.setItem(
                wiersz, 3, QTableWidgetItem(dokument.kontrahent_nip or "")
            )
            self._tabela_lezace.setItem(
                wiersz, 4, QTableWidgetItem(dokument.data_dokumentu or "brak daty")
            )
        if not lezace:
            self._etykieta_lezace.setText(
                "Brak dokumentów leżących bez księgowania — każdy dokument ma datę "
                "i jest powiązany."
            )
        else:
            self._etykieta_lezace.setText(
                f"{len(lezace)} "
                + (
                    "dokument"
                    if len(lezace) == 1
                    else "dokumenty"
                    if len(lezace) < 5
                    else "dokumentów"
                )
                + " leżących bez księgowania."
            )
        self._selekcja_lezace_zmieniona()

    def _pokaz_duplikaty(self, duplikaty: list[tuple[Dokument, Dokument]]) -> None:
        self._duplikaty = duplikaty
        self._tabela_duplikaty.setRowCount(len(duplikaty))
        for wiersz, (a, b) in enumerate(duplikaty):
            self._tabela_duplikaty.setItem(wiersz, 0, QTableWidgetItem(_opis_dokumentu(a)))
            self._tabela_duplikaty.setItem(wiersz, 1, QTableWidgetItem(_opis_dokumentu(b)))
            self._tabela_duplikaty.setItem(
                wiersz,
                2,
                QTableWidgetItem(f"{a.kontrahent_nip or ''} / {a.numer_dokumentu or ''}"),
            )
            self._tabela_duplikaty.setItem(
                wiersz, 3, QTableWidgetItem("ten sam numer u tego kontrahenta")
            )
        okres = self._pole_okres.text().strip()
        if not duplikaty:
            self._etykieta_duplikaty.setText(
                f"Brak możliwych duplikatów do rozstrzygnięcia w {okres}."
                if okres
                else "Brak możliwych duplikatów do rozstrzygnięcia."
            )
        else:
            self._etykieta_duplikaty.setText(
                f"{len(duplikaty)} "
                + (
                    "możliwy duplikat"
                    if len(duplikaty) == 1
                    else "możliwe duplikaty"
                    if len(duplikaty) < 5
                    else "możliwych duplikatów"
                )
                + (f" do rozstrzygnięcia w {okres}." if okres else " do rozstrzygnięcia.")
            )
        self._selekcja_duplikaty_zmieniona()

    def _pokaz_porownanie(self, porownanie: PorownanieDuplikatu) -> None:
        _PorownanieDialog(porownanie, parent=self).exec()

    def _pokaz_powiazane(self, powiazane: tuple[DokumentPowiazany, ...]) -> None:
        self._powiazane = powiazane
        self._model_powiazane.ustaw_wiersze(powiazane)
        self._etykieta_powiazane.setText(
            "Nie ma dokumentów powiązanych z encjami."
            if not powiazane
            else f"Powiązanych dokumentów: {len(powiazane)}. Odwiązany dokument wraca do leżących bez księgowania."
        )
        self._selekcja_powiazane_zmieniona()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_ENCJE:
            # Błąd listy żyje w oknie „Powiąż…”: nie zajmuje ekranu głównego i nie zostawia dialogu w „Ładowanie listy…”.
            if self._dialog_powiazania is not None:
                self._dialog_powiazania.pokaz_blad_listy()
            pokaz_blad_domenowy(self, wyjatek)
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczony_dokument_lezacy(self) -> Dokument | None:
        indeksy = self._tabela_lezace.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._lezace[wiersz] if wiersz < len(self._lezace) else None

    def _zaznaczona_para_duplikatu(self) -> tuple[Dokument, Dokument] | None:
        indeksy = self._tabela_duplikaty.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._duplikaty[wiersz] if wiersz < len(self._duplikaty) else None

    def _selekcja_lezace_zmieniona(self) -> None:
        # Dwa stany, dwie osobne bramki — nigdy oba przyciski naraz
        # (patrz `_stan_dokumentu_lezacego`): dokument BEZ daty dostaje
        # WYŁĄCZNIE „Ustaw datę…", dokument Z datą (a więc niepowiązany)
        # WYŁĄCZNIE „Powiąż…".
        dokument = self._zaznaczony_dokument_lezacy()
        if dokument is None:
            self._przycisk_ustaw_date.setEnabled(False)
            self._przycisk_powiaz.setEnabled(False)
            return
        brak_daty = not dokument.data_dokumentu
        self._przycisk_ustaw_date.setEnabled(brak_daty)
        self._przycisk_powiaz.setEnabled(not brak_daty)

    def _zaznaczony_powiazany(self) -> DokumentPowiazany | None:
        indeksy = self._tabela_powiazane.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._powiazane[wiersz] if wiersz < len(self._powiazane) else None

    def _selekcja_powiazane_zmieniona(self) -> None:
        self._przycisk_odwiaz.setEnabled(self._zaznaczony_powiazany() is not None)

    def _selekcja_duplikaty_zmieniona(self) -> None:
        wybrana = self._zaznaczona_para_duplikatu() is not None
        self._przycisk_porownaj.setEnabled(wybrana)
        self._przycisk_to_duplikat.setEnabled(wybrana)
        self._przycisk_to_rozne.setEnabled(wybrana)

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)
        self._przycisk_teka.setEnabled(not zajety)
        self._przycisk_umowa_dodaj.setEnabled(not zajety)
        self._przycisk_umowy_odswiez.setEnabled(not zajety)
        if zajety:
            self._przycisk_umowa_zamknij.setEnabled(False)
        else:
            self._selekcja_umow_zmieniona()
        if zajety:
            self._przycisk_ustaw_date.setEnabled(False)
            self._przycisk_powiaz.setEnabled(False)
            self._przycisk_porownaj.setEnabled(False)
            self._przycisk_to_duplikat.setEnabled(False)
            self._przycisk_to_rozne.setEnabled(False)
            self._przycisk_odwiaz.setEnabled(False)
        else:
            self._selekcja_lezace_zmieniona()
            self._selekcja_duplikaty_zmieniona()
            self._selekcja_powiazane_zmieniona()

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- akcje ---

    def _ustaw_date(self) -> None:
        dokument = self._zaznaczony_dokument_lezacy()
        if dokument is None:
            return
        dialog = _UstawDateDialog(dokument, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.data_dokumentu()
        if data is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USTAW_DATE,
            polecenia.ustaw_date_dokumentu,
            dokument.id,
            data,
            opis=f"Ustawienie daty dokumentu #{dokument.id} na {data}.",
        )

    def _zadaj_encje_do_powiazania(self, encja_typ: str, rodzaj_dokumentu: str) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_ENCJE,
            polecenia.pobierz_encje_do_powiazania,
            rodzaj_dokumentu=rodzaj_dokumentu,
            encja_typ=encja_typ,
            opis=f"Lista encji typu {encja_typ} do powiązania.",
        )

    def _powiaz(self) -> None:
        dokument = self._zaznaczony_dokument_lezacy()
        if dokument is None:
            return
        dialog = _PowiazDialog(dokument, zadaj_liste=self._zadaj_encje_do_powiazania, parent=self)
        self._dialog_powiazania = dialog
        try:
            wybrano = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._dialog_powiazania = None
        if not wybrano:
            return
        encja_typ = dialog.encja_typ()
        encja_id = dialog.encja_id()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POWIAZ,
            polecenia.powiaz_dokument_z_encja,
            dokument.id,
            opis=(
                f"Powiązanie dokumentu #{dokument.id} z {encja_typ} id={encja_id}."
            ),
            encja_typ=encja_typ,
            encja_id=encja_id,
        )

    def _porownaj(self) -> None:
        para = self._zaznaczona_para_duplikatu()
        if para is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POROWNAJ,
            polecenia.porownaj_duplikat_dokumentow,
            para[0].id,
            para[1].id,
        )

    def _oznacz_duplikat(self) -> None:
        para = self._zaznaczona_para_duplikatu()
        if para is None:
            return
        dialog = _PotwierdzDuplikatDialog(para[0], para[1], parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OZNACZ_DUP,
            polecenia.oznacz_dokument_duplikatem,
            para[0].id,
            para[1].id,
            opis=f"Oznaczenie dokumentów #{para[0].id}/#{para[1].id} jako duplikatu.",
        )

    def _oznacz_rozne(self) -> None:
        para = self._zaznaczona_para_duplikatu()
        if para is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OZNACZ_NIE_DUP,
            polecenia.oznacz_dokumenty_rozne,
            para[0].id,
            para[1].id,
            opis=f"Oznaczenie dokumentów #{para[0].id}/#{para[1].id} jako różnych.",
        )

    def _odwiaz(self) -> None:
        dokument = self._zaznaczony_powiazany()
        if dokument is None:
            return
        tresc = (
            f"Dokument #{dokument.dokument_id}, numer {dokument.numer or 'bez numeru'}, zostanie odwiązany od "
            f"encji {_opis_encji(dokument)}. Dokument wróci do leżących bez księgowania.\n\n"
            "Program odmawia, gdy zapis w księgach stoi na tym dokumencie (jego czynny dekret, dokument źródłowy faktury "
            "albo jedyny dokument encji) albo gdy dokument jest przypięty do wpłaty lub umowy. Skan dopięty do "
            "zaksięgowanej faktury odpina się bez storna."
        )
        odpowiedz = QMessageBox.question(
            self,
            "Odwiązać dokument?",
            tresc,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODWIAZ,
            polecenia.odwiaz_dokument_z_encja,
            dokument.dokument_id,
            opis=f"Odwiązanie dokumentu #{dokument.dokument_id} od {dokument.encja_typ} nr {dokument.encja_id}.",
        )

    def _teka(self) -> None:
        """ZIP miesiąca dla księgowej — ten sam adapter co CLI `faktury teka`
        i POST strony (`polecenia.zbuduj_teke_ksiegowa`). Okres bierze z pola
        `RRRR-MM` tego ekranu; zły zapis odmawia TU komunikatem, bo adapter
        bierze rok i miesiąc jako liczby i nie ma czego zlecać."""
        okres = self._okres()
        if okres is None:
            return
        dopasowanie = re.fullmatch(r"(\d{4})-(\d{2})", okres)
        if dopasowanie is None:
            QMessageBox.warning(
                self, "Brak danych", f"Okres {okres!r} nie jest zapisem RRRR-MM."
            )
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_TEKA,
            polecenia.zbuduj_teke_ksiegowa,
            opis=f"Teka dla księgowej za {okres}.",
            rok=int(dopasowanie.group(1)),
            miesiac=int(dopasowanie.group(2)),
        )

    # --- rejestr umów i polis ---

    def showEvent(self, zdarzenie) -> None:
        super().showEvent(zdarzenie)
        if not self._umowy_wczytane:
            self._odswiez_umowy()

    def _odswiez_umowy(self) -> None:
        self._umowy_wczytane = True
        self._kontekst.wyslij(self._watek, _POL_UMOWY, polecenia.lista_umow)

    def _pokaz_umowy(self, umowy) -> None:
        self._umowy = tuple(umowy)
        self._tabela_umow.setRowCount(len(self._umowy))
        for wiersz, umowa in enumerate(self._umowy):
            wartosci = (
                str(umowa.id),
                umowa.rodzaj,
                umowa.nazwa,
                umowa.kontrahent or "",
                umowa.numer or "",
                umowa.data_wygasniecia.isoformat() if umowa.data_wygasniecia else "bezterminowa",
                f"zamknięta od {umowa.zamknieta_dnia.isoformat()}" if umowa.zamknieta_dnia else "otwarta",
            )
            for kolumna, tekst in enumerate(wartosci):
                self._tabela_umow.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        if self._umowy:
            self._etykieta_umow.setText(f"Umów i polis w rejestrze: {len(self._umowy)}.")
        else:
            self._etykieta_umow.setText(
                "Rejestr umów i polis jest pusty. Dodaj umowę albo polisę przyciskiem poniżej."
            )
        self._selekcja_umow_zmieniona()

    def _zaznaczona_umowa(self):
        indeksy = self._tabela_umow.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._umowy[wiersz] if wiersz < len(self._umowy) else None

    def _selekcja_umow_zmieniona(self) -> None:
        umowa = self._zaznaczona_umowa()
        self._przycisk_umowa_zamknij.setEnabled(umowa is not None and umowa.zamknieta_dnia is None)

    def _dodaj_umowe(self) -> None:
        dialog = _DodajUmoweDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        wartosci = dialog.wartosci()
        plik = dialog.plik()
        # Zdalnie skan idzie bajtami (`PlikZLaptopa`, wątek zamienia go na `dodaj_umowe_z_bajtow`).
        # Wątek lokalny dostaje zwykłą ścieżkę. Brak skanu to `None`, bez żadnego pliku.
        plik_do_wyslania: Path | PlikZLaptopa | None = plik
        if plik is not None and self._watek.tryb_zdalny:
            plik_do_wyslania = PlikZLaptopa(plik)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_UMOWA_DODAJ,
            polecenia.dodaj_umowe,
            opis=f"Dodanie umowy albo polisy: {wartosci['nazwa']}.",
            rodzaj=wartosci["rodzaj"],
            nazwa=wartosci["nazwa"],
            data_wygasniecia_tekst=wartosci["wygasa"] or None,
            bezterminowa=wartosci["bezterminowa"] == "tak",
            kontrahent=wartosci["kontrahent"] or None,
            numer=wartosci["numer"] or None,
            uwagi=wartosci["uwagi"] or None,
            plik=plik_do_wyslania,
        )

    def _zamknij_umowe(self) -> None:
        umowa = self._zaznaczona_umowa()
        if umowa is None or umowa.zamknieta_dnia is not None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zamknąć umowę?",
            f"Umowa nr {umowa.id} ({umowa.nazwa}) zostanie zamknięta z dzisiejszym dniem. "
            "Skrzynka przestanie o niej przypominać. Zamknąć?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_UMOWA_ZAMKNIJ,
            polecenia.zamknij_umowe,
            umowa.id,
            dzisiaj=date.today(),
            opis=f"Zamknięcie umowy nr {umowa.id}.",
        )

    def _pokaz_dodanie_umowy(self, wynik) -> None:
        tresc = f"Zapisano umowę nr {wynik.umowa_id}."
        if wynik.dokument_id is not None:
            tresc += f" Skan w rejestrze dokumentów: nr {wynik.dokument_id}."
        if wynik.ostrzezenia:
            tresc += "\n" + "\n".join(wynik.ostrzezenia)
        QMessageBox.information(self, "Rejestr umów i polis", tresc)

    def _pokaz_zamkniecie_umowy(self, wynik) -> None:
        QMessageBox.information(
            self, "Rejestr umów i polis", f"Zamknięto umowę nr {wynik.id} ({wynik.nazwa})."
        )

    def _pokaz_wynik_teki(self, wynik) -> None:
        self._panel_teki.ustaw_pliki([wynik.sciezka_zip])
        braki = "".join(f"\n  brak: {b}" for b in wynik.braki)
        QMessageBox.information(
            self,
            "Teka dla księgowej",
            f"Gotowa: {opis_pliku(wynik.sciezka_zip, tryb_zdalny=self._watek.tryb_zdalny)}\n"
            f"Plików w ZIP: {len(wynik.pliki)} (ze spisem SHA-256).{braki}",
        )
