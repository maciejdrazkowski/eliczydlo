"""Ekran Kontrahenci: lista z
cache (NIP, nazwa, adres, status VAT, data weryfikacji), sprawdzenie NIP
na żądanie.

Druga sekcja ekranu („Do zapłaty — rachunki do sprawdzenia")
odpowiada na inne pytanie niż lista wyżej: nie „kto to jest", tylko „czy
wolno przelać". Faktury powyżej 15 000 zł, dla których nie ma jeszcze
potwierdzenia rachunku w wykazie MF, muszą być widoczne bez szukania —
zapłata na rachunek spoza wykazu wyklucza wydatek z kosztów uzyskania
przychodu, więc pominięta faktura kosztuje podatek, a nie wygodę.

Sprawdzenie NIP woła WYŁĄCZNIE `uslugi.kontrahenci.sprawdz_i_zapisz_cache`
(przez `polecenia.sprawdz_kontrahenta`, ta sama kompozycja co kreator
faktur, bez dublowania tej kompozycji). Wątek
interfejsu (ten moduł) NIGDY nie dotyka bazy — ten sam wzorzec co
pozostałe ekrany.

## Trzecia sekcja: „Rachunki i biała lista VAT"

Sekcja „Do zapłaty" wyżej jest WORKLISTĄ — pokazuje faktury, którym
BRAKUJE jeszcze sprawdzenia. Ta trzecia sekcja jest AUDYTEM — pokazuje,
co program już USTALIŁ o rachunkach kontrahentów, i to dla WSZYSTKICH
sprawdzonych par (nip, rachunek), nie tylko dla bieżącego miesiąca.
Dane dają `uslugi.kontrahenci.wiersze_kontrahentow` i
`historia_weryfikacji_rachunku`.

`historia_weryfikacji_rachunku` ma znaczenie większe niż samo „ciekawe
dane": przy sporze z urzędem liczy się, czy rachunek był na białej
liście W DNIU ZAPŁATY, nie dziś — a to jest JEDYNE miejsce w programie,
gdzie ta informacja w ogóle żyje (`weryfikacja_rachunku`, migracja
0018, `data_sprawdzenia` na każdym wpisie).

Tabela tej sekcji jest CELOWO płaska — jeden wiersz na parę (kontrahent,
rachunek), nie kaskada „zaznacz kontrahenta -> zobacz jego rachunki".
Wybór ten sam, którego szuka `gui/README.md`, sekcja „Przemalowanie
widgetu zależnego od zaznaczenia": kaskada dwupoziomowa nie
jest tu potrzebna, więc jej nie budowałem — płaska tabela nie ma czego
przemalowywać poza włączeniem jednego przycisku.

Licznik „Biała lista VAT (okres)" nad sekcją „Do zapłaty" woła `uslugi.
kontrahenci.liczniki_bialej_listy` — funkcja udokumentowana jako
przeznaczona PRZEDE WSZYSTKIM dla kafla tego samego tytułu na ekranie
„VAT i JPK" (dziewięć stanów, w tym
awaria usługi zewnętrznej). To wywołanie NIE zamyka tamtego zadania —
jest tylko drugim, uzupełniającym odbiorcą tej samej funkcji odczytu,
bez zmiany jej kontraktu.

## Czwarta sekcja: „Rejestry urzędowe: GUS i VIES"

Sprawdzenie w REGON (GUS BIR1) i w VIES to dwie dalsze kontrole tej samej
karty kontrahenta. Obie idą WYŁĄCZNIE na polecenie (przycisk), przez
`WatekBazy`, wołając `polecenia.sprawdz_kontrahenta_gus` i
`polecenia.sprawdz_vies_kontrahenta` — te same adaptery co CLI i strona.
GUS działa domyślnie w środowisku testowym; wybór środowiska
produkcyjnego jest na ekranie, bo wymaga sekretu (`klucz-gus.txt`), ale
nigdy nie jest zapamiętywany. Podmiot znaleziony w GUS z adresem trafia
do `kontrahenci_cache` tylko dla `prod` (dane z GUS testowego się tam nie zapisują), czyli na tę samą listę co wyniki białej listy,
więc po jego wyniku ekran odświeża listę; VIES zostawia dowód sprawdzenia
w dzienniku zdarzeń i niczego na ekranie nie zmienia.

Zapłata faktury zakupu z zaznaczonego wiersza „Do zapłaty” ma cztery akcje, a każda
woła adapter `polecenia` (ta sama funkcja co CLI): zawiadomienie ZAW-NR dla rachunku
z pola nad nią, zapis zapłaty gotówką bez rachunku (kwota idzie napisem, bo okno nie
importuje `decimal`), cofnięcie ostatniej zapłaty gotówką z powodem (w dzienniku) i komunikat kosztu, który liczy `uslugi.kontrahenci`, okno tylko
go pokazuje. Daty startują puste, bo dzień zdarzenia podaje właściciel."""

from __future__ import annotations

from datetime import date
from typing import cast

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.model_kontrahenci import ModelKontrahenci
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    PustyStan,
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.ksef.zbiorcze import WygenerowanyIdentyfikator
from eliczydlo.kontrahenci.bialalista import KomunikatKosztu, WynikWeryfikacji
from eliczydlo.kontrahenci.gus import SRODOWISKA, SRODOWISKO_TEST, WynikGus
from eliczydlo.kontrahenci.vies import WynikVies
from eliczydlo.podatki import rejestr_regul
from eliczydlo.uslugi.kontrahenci import (
    CofnietaZaplata,
    FakturaZZaplataBezRachunku,
    WierszKontrahenta,
    WpisWeryfikacji,
)

#: Etykieta, nazwa ikony i token koloru dla każdego z czterech kafelków
#: KPI na górze ekranu — te same liczby, które program już liczy
#: (`_model.rowCount` i `liczniki_bialej_listy`), tylko wyniesione nad
#: tabele. Żadna z tych liczb nie jest wymyślona na potrzeby układu —
#: patrz `_odswiez_kafelek_liczby`/`_pokaz_liczniki`.
_KAFELEK_LISTA = ("Kontrahentów w kartotece", "kartoteki", styl.AKCENT)
_KAFELEK_SPRAWDZONE = ("Sprawdzone (biała lista, okres)", "sukces", styl.SUKCES)
_KAFELEK_OSTRZEZENIE = ("Ostrzeżenie (biała lista, okres)", "ostrzezenie", styl.OSTRZEZENIE)
_KAFELEK_NIESPRAWDZONE = ("Niesprawdzone (biała lista, okres)", "oczekuje", styl.TEKST_DRUGORZEDNY)


# Kafelek KPI współdzielony
# — ta klasa była tu prywatną kopią do zadania: kontrahenci,
#: rachunki_bankowe, profile_podatkowe i profile_ubezpieczeniowe miały
#: cztery identyczne kafelki, rozjeżdżające się przy pierwszej zmianie
#: rytmu (patrz docstring `KafelekLiczby` w `powloka.py`).

_POL_LISTA = "kontrahenci_lista"
_POL_SPRAWDZ = "kontrahenci_sprawdz"
_POL_DO_ZAPLATY = "kontrahenci_do_zaplaty"
_POL_SPRAWDZ_RACHUNEK = "kontrahenci_sprawdz_rachunek"
_POL_WIERSZE_KONTRAHENTOW = "kontrahenci_wiersze"
_POL_HISTORIA_RACHUNKU = "kontrahenci_historia_rachunku"
_POL_LICZNIKI = "kontrahenci_liczniki_bialej_listy"
_POL_SPRAWDZ_GUS = "kontrahenci_sprawdz_gus"
_POL_SPRAWDZ_VIES = "kontrahenci_sprawdz_vies"
_POL_ZAW_NR = "kontrahenci_zaw_nr"
_POL_ZAWIADOMIENIA = "kontrahenci_zawiadomienia"
_POL_USUN_ZAW_NR = "kontrahenci_usun_zaw_nr"
_POL_ZAPLATA_BEZ_RACHUNKU = "kontrahenci_zaplata_bez_rachunku"
_POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU = "kontrahenci_cofnij_zaplate_bez_rachunku"
_POL_ZAPLATY_DO_COFNIECIA = "kontrahenci_zaplaty_do_cofniecia"
_POL_IDENTYFIKATOR_ZBIORCZY = "kontrahenci_identyfikator_zbiorczy"
_POL_KOMUNIKAT_KOSZTU = "kontrahenci_komunikat_kosztu"
_POL_DODAJ = "kontrahenci_dodaj"

_KOLUMNY_DO_ZAPLATY: tuple[str, ...] = (
    "Faktura",
    "Dostawca",
    "NIP",
    "Brutto",
    "Wystawiona",
    "Tytuł przelewu",
    "Komunikat MPP",
    "Art. 108g",
)

#: Kolumna "Adres" (indeks 2) ma stałą szerokość, a nie resztę miejsca: adres jest najdłuższą
#: treścią tabeli, a rozciągana kolumna przy pozostałych dopasowanych do treści ściskała się
#: do kilkunastu pikseli. Tabela przewija się w poziomie (ten sam wzorzec co faktury).
_KOLUMNA_ADRESU = 2
_SZEROKOSC_ADRESU = 240

_KOLUMNY_RACHUNKOW: tuple[str, ...] = (
    "NIP",
    "Nazwa",
    "Rachunek",
    "Biała lista VAT",
    "Data sprawdzenia",
)

#: `RachunekKontrahenta.stan` -> etykieta czytelna dla właściciela — te
#: same trzy wartości co `uslugi.bank.WierszRachunku.biala_lista_status`
#: świadomie powtórzone tu (patrz docstring `RachunekKontrahenta`).
_ETYKIETY_STANU_RACHUNKU: dict[str, str] = {
    "zweryfikowany": "Zweryfikowany",
    "poza_weryfikacja": "Poza wykazem",
    "niesprawdzony": "Niesprawdzony (błąd zapytania)",
}


def _etykieta_stanu_rachunku(stan: str) -> str:
    return _ETYKIETY_STANU_RACHUNKU.get(stan, stan)


def _owin(uklad: QHBoxLayout) -> QWidget:
    """Owija poziomy pasek kontrolek (pole + przycisk) w `QWidget`, żeby
    dało się go dodać do `Karta.dodaj`, która przyjmuje widżety, nie
    layouty — `Karta` sama jest jednym `QVBoxLayout` i nie ma metody
    przyjmującej `QLayout` bezpośrednio."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


class _DodajKontrahentaDialog(QDialog):
    """Trzy pola bez wartości domyślnych. NIP, nazwę i adres waliduje usługa, więc dialog
    tylko je zbiera (ten sam wymóg co CLI `kontrahenci dodaj`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj kontrahenta")
        self._nip = QLineEdit()
        self._nip.setPlaceholderText("10 cyfr")
        self._nazwa = QLineEdit()
        self._adres = QLineEdit()
        formularz = QFormLayout()
        formularz.addRow("NIP:", self._nip)
        formularz.addRow("Nazwa:", self._nazwa)
        formularz.addRow("Adres:", self._adres)
        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)
        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def nip(self) -> str:
        return self._nip.text().strip()

    def nazwa(self) -> str:
        return self._nazwa.text().strip()

    def adres(self) -> str:
        return self._adres.text().strip()


class EkranKontrahenci(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._stan = stan
        self._watek = watek
        #: Powłoka okna — wiązana LENIWIE, przy pierwszym
        #: zleceniu (patrz `dialogi.PowlokaEkranu`). Od tej pory każde
        #: zlecenie idzie przez `self._kontekst.wyslij(self._watek, ...)`
        #: zamiast `self._watek.wykonaj`, a każda odpowiedź jest
        #: sprawdzana `przyjmij` — inaczej wynik zlecony dla podmiotu A
        #: wpadałby na ekran opisany podmiotem B.
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )

        self._naglowek = naglowek_ekranu("Kontrahenci")

        # Kafelki KPI (patrz `powloka.KafelekLiczby`) — cztery liczby,
        # które ten ekran i tak już liczy, wyniesione nad tabele.
        self._kafelek_lista = KafelekLiczby(*_KAFELEK_LISTA)
        self._kafelek_sprawdzone = KafelekLiczby(*_KAFELEK_SPRAWDZONE)
        self._kafelek_ostrzezenie = KafelekLiczby(*_KAFELEK_OSTRZEZENIE)
        self._kafelek_niesprawdzone = KafelekLiczby(*_KAFELEK_NIESPRAWDZONE)

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        self._model = ModelKontrahenci()
        self._tabela = QTableView()
        self._tabela.setModel(self._model)
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        naglowek_tabeli = self._tabela.horizontalHeader()
        for kolumna in range(self._model.columnCount()):
            if kolumna == _KOLUMNA_ADRESU:
                naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.Interactive)
                naglowek_tabeli.resizeSection(kolumna, _SZEROKOSC_ADRESU)
            else:
                naglowek_tabeli.setSectionResizeMode(kolumna, QHeaderView.ResizeMode.ResizeToContents)

        self._pole_nip = QLineEdit()
        self._pole_nip.setPlaceholderText("NIP do sprawdzenia")
        self._przycisk_dodaj = QPushButton("Dodaj kontrahenta…")
        self._przycisk_dodaj.clicked.connect(self._dodaj_kontrahenta)
        self._przycisk_sprawdz = QPushButton("Sprawdź NIP")
        self._przycisk_sprawdz.setProperty("rola", "glowny")
        self._przycisk_odswiez = QPushButton("Odśwież")

        pasek = QHBoxLayout()
        pasek.addWidget(self._pole_nip)
        pasek.addWidget(self._przycisk_sprawdz)
        pasek.addWidget(self._przycisk_dodaj)
        pasek.addStretch()
        pasek.addWidget(self._przycisk_odswiez)

        # Stan 6 (usługa zewnętrzna niedostępna) — jedyny TRWAŁY ślad
        #: awarii białej listy MF, patrz
        #: `_ustaw_status_bialej_listy`. Puste na starcie: dopóki nikt nic
        #: nie sprawdzał, nie ma o czym ostrzegać.
        self._status_bialej_listy = QLabel()
        self._status_bialej_listy.setWordWrap(True)

        # Stan 3 — pusta
        # tabela kontrahentów sama w sobie nie mówi nic — może znaczyć
        #: „nikogo jeszcze nie sprawdzono" (stan 3) tak samo jak
        #: „ładowanie się nie powiodło" wyglądałoby identycznie bez
        #: wyjaśnienia. `_stos_lista` pokazuje `_tabela` albo
        #: `_pusty_stan` — nigdy oba naraz. Ten ekran nie ma filtra na tej
        #: tabeli, więc stanu 4 (pusty PO filtrze) tu nie ma — jedyna
        #: gałąź to „nic jeszcze".
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_lista = QStackedWidget()
        self._stos_lista.addWidget(self._tabela)
        self._stos_lista.addWidget(self._pusty_stan)

        #: Pozycje pokazane w tabeli „do zapłaty", w tej samej kolejności
        #: co wiersze — zaznaczenie wiersza musi dać dostęp do NIP-u i id
        #: faktury, a tych nie wolno odczytywać z powrotem z komórek.
        self._pozycje_do_zaplaty: list = []
        #: Numer faktury, za którą poszedł zapis zapłaty gotówką: potwierdzenie pokazuje ją, a nie zaznaczenie.
        self._faktura_zapisu_zaplaty = ""
        #: Id faktury, za którą poszedł zapis albo cofnięcie zapłaty. Komunikat kosztu idzie po nim, nie po zaznaczeniu,
        #: bo po odświeżeniu listy zaznaczenie znika.
        self._id_zapisu_zaplaty = 0
        #: Faktury z zapłatą bez rachunku do cofnięcia; pozycja `_combo_cofniecia` ma ten sam indeks.
        self._faktury_do_cofniecia: list[FakturaZZaplataBezRachunku] = []

        self._tabela_do_zaplaty = QTableWidget(0, len(_KOLUMNY_DO_ZAPLATY))
        self._tabela_do_zaplaty.setHorizontalHeaderLabels(_KOLUMNY_DO_ZAPLATY)
        zastosuj_wyglad_tabeli(self._tabela_do_zaplaty)
        # Wiele zaznaczeń tylko dla identyfikatora zbiorczego; ZAW-NR i zapłata biorą bieżący wiersz.
        self._tabela_do_zaplaty.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        # Zmiana zaznaczenia zmienia fakturę, za którą poszedłby zapis: pola z poprzedniej zostają puste.
        self._tabela_do_zaplaty.itemSelectionChanged.connect(self._wyczysc_pola_faktury)
        self._tabela_do_zaplaty.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self._werdykt_do_zaplaty = QLabel()
        self._werdykt_do_zaplaty.setWordWrap(True)
        # Tytuł przelewu za wszystkie faktury jednego dostawcy z listy (art. 108g ustawy o VAT).
        self._etykieta_zbiorcze = QLabel()
        self._etykieta_zbiorcze.setWordWrap(True)

        self._pole_rachunek = QLineEdit()
        self._pole_rachunek.setPlaceholderText(
            "Numer rachunku z faktury (NRB — spacje wolno zostawić)"
        )
        self._przycisk_sprawdz_rachunek = QPushButton("Sprawdź rachunek")

        pasek_rachunku = QHBoxLayout()
        pasek_rachunku.addWidget(self._pole_rachunek)
        pasek_rachunku.addWidget(self._przycisk_sprawdz_rachunek)

        # Zapłata wybranej faktury: ZAW-NR, zapłata gotówką i komunikat kosztu.
        # Daty startują puste, bo dzień zdarzenia wybiera właściciel (reguła 5).
        self._data_zaw_nr = PoleDatyBezWartosciPoczatkowej()
        self._przycisk_zaw_nr = QPushButton("Zapisz ZAW-NR")
        pasek_zaw_nr = QHBoxLayout()
        pasek_zaw_nr.addWidget(QLabel("Złożono ZAW-NR:"))
        pasek_zaw_nr.addWidget(self._data_zaw_nr)
        pasek_zaw_nr.addWidget(self._przycisk_zaw_nr)
        pasek_zaw_nr.addStretch()

        # Zapisane ZAW-NR: wpis z błędną datą da się usunąć z powodem, który zostaje w dzienniku.
        self._tabela_zaw_nr = QTableWidget(0, 4)
        self._tabela_zaw_nr.setHorizontalHeaderLabels(["Nr wpisu", "NIP dostawcy", "Rachunek", "Złożono"])
        self._tabela_zaw_nr.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_zaw_nr.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_zaw_nr.verticalHeader().setVisible(False)
        self._pole_powod_usuniecia_zaw_nr = QLineEdit()
        self._pole_powod_usuniecia_zaw_nr.setPlaceholderText("Powód usunięcia zaznaczonego wpisu")
        self._przycisk_usun_zaw_nr = QPushButton("Usuń zaznaczone ZAW-NR")
        pasek_usun_zaw_nr = QHBoxLayout()
        pasek_usun_zaw_nr.addWidget(QLabel("Usunięcie ZAW-NR:"))
        pasek_usun_zaw_nr.addWidget(self._pole_powod_usuniecia_zaw_nr)
        pasek_usun_zaw_nr.addWidget(self._przycisk_usun_zaw_nr)
        pasek_usun_zaw_nr.addStretch()

        self._pole_kwota_zaplaty = QLineEdit()
        self._pole_kwota_zaplaty.setPlaceholderText("Kwota zapłaty gotówką, zł")
        self._data_zaplaty = PoleDatyBezWartosciPoczatkowej()
        self._przycisk_zaplata = QPushButton("Zapisz zapłatę bez rachunku")
        self._przycisk_cofnij_zaplate = QPushButton("Cofnij ostatnią zapłatę bez rachunku…")
        self._przycisk_komunikat_kosztu = QPushButton("Komunikat kosztu")
        self._przycisk_identyfikator = QPushButton("Identyfikator zbiorczy KSeF…")
        pasek_zaplaty = QHBoxLayout()
        pasek_zaplaty.addWidget(QLabel("Zapłata gotówką:"))
        pasek_zaplaty.addWidget(self._pole_kwota_zaplaty)
        pasek_zaplaty.addWidget(self._data_zaplaty)
        pasek_zaplaty.addWidget(self._przycisk_zaplata)
        pasek_zaplaty.addWidget(self._przycisk_komunikat_kosztu)
        pasek_zaplaty.addStretch()
        # Cofnięcie bierze fakturę z osobnej listy: pomyłkowa zapłata na pełną kwotę wypada z „Do zapłaty”.
        self._combo_cofniecia = QComboBox()
        pasek_cofniecia = QHBoxLayout()
        pasek_cofniecia.addWidget(QLabel("Zapłata bez rachunku do cofnięcia:"))
        pasek_cofniecia.addWidget(self._combo_cofniecia)
        pasek_cofniecia.addWidget(self._przycisk_cofnij_zaplate)
        pasek_cofniecia.addStretch()
        self._werdykt_kosztu = QLabel()
        self._werdykt_kosztu.setWordWrap(True)
        #: Numer faktury, której dotyczy werdykt kosztu: odpowiedź może przyjść po zmianie zaznaczenia.
        self._numer_kosztu: str = ""

        # ---: Rachunki i biała lista VAT ---
        self._etykieta_liczniki = QLabel()
        self._etykieta_liczniki.setWordWrap(True)

        #: Wiersze płaskie (kontrahent, rachunek) w TEJ SAMEJ kolejności
        #: co tabela — patrz docstring modułu, „Trzecia sekcja": zaznaczenie
        #: wiersza musi dać dostęp do (nip, rachunek), a tych nie wolno
        #: odczytywać z powrotem z komórek.
        self._wiersze_rachunkow: list[tuple[str, str, str]] = []
        self._tabela_rachunkow = QTableWidget(0, len(_KOLUMNY_RACHUNKOW))
        self._tabela_rachunkow.setHorizontalHeaderLabels(_KOLUMNY_RACHUNKOW)
        zastosuj_wyglad_tabeli(self._tabela_rachunkow)
        self._tabela_rachunkow.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._tabela_rachunkow.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self._tabela_rachunkow.selectionModel().selectionChanged.connect(
            self._selekcja_rachunku_zmieniona
        )
        self._przycisk_historia_rachunku = QPushButton("Pokaż historię weryfikacji…")
        self._przycisk_historia_rachunku.setEnabled(False)
        self._werdykt_rachunkow = QLabel()
        self._werdykt_rachunkow.setWordWrap(True)
        # ---: Rejestry urzędowe: GUS i VIES ---
        # Combo zaczyna się na środowisku testowym i NIGDY nie zapamiętuje
        # wyboru: sprawdzenie na prod wymaga sekretu `klucz-gus.txt`, więc
        # jego wybór musi być świadomym poleceniem w tej chwili, nie
        # ustawieniem zapamiętanym wstecz.
        self._pole_nip_gus = QLineEdit()
        self._pole_nip_gus.setPlaceholderText("NIP do sprawdzenia w REGON (GUS)")
        self._srodowisko_gus = QComboBox()
        self._srodowisko_gus.addItems(list(SRODOWISKA))
        self._przycisk_sprawdz_gus = QPushButton("Sprawdź w GUS")

        pasek_gus = QHBoxLayout()
        pasek_gus.addWidget(self._pole_nip_gus)
        pasek_gus.addWidget(self._srodowisko_gus)
        pasek_gus.addWidget(self._przycisk_sprawdz_gus)

        self._pole_kod_vat = QLineEdit()
        self._pole_kod_vat.setPlaceholderText("Kod VAT UE do VIES (np. DE123456789)")
        self._przycisk_sprawdz_vies = QPushButton("Sprawdź VIES")

        pasek_vies = QHBoxLayout()
        pasek_vies.addWidget(self._pole_kod_vat)
        pasek_vies.addWidget(self._przycisk_sprawdz_vies)

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_sprawdzone,
            self._kafelek_ostrzezenie,
            self._kafelek_niesprawdzone,
        ):
            kafelki.addWidget(kafelek)

        karta_lista = Karta("Kontrahenci")
        karta_lista.dodaj(_owin(pasek))
        karta_lista.dodaj(self._status_bialej_listy)
        karta_lista.dodaj(self._stos_lista)

        karta_do_zaplaty = Karta("Do zapłaty — rachunki do sprawdzenia")
        self._banner_do_zaplaty = BannerBezPolaczenia(
            "Lista „Do zapłaty” wróci po przywróceniu połączenia i odświeżeniu.", parent=self
        )
        karta_do_zaplaty.dodaj(self._banner_do_zaplaty)
        karta_do_zaplaty.dodaj(self._etykieta_liczniki)
        karta_do_zaplaty.dodaj(self._tabela_do_zaplaty)
        karta_do_zaplaty.dodaj(self._etykieta_zbiorcze)
        karta_do_zaplaty.dodaj(self._werdykt_do_zaplaty)
        karta_do_zaplaty.dodaj(_owin(pasek_rachunku))
        karta_do_zaplaty.dodaj(_owin(pasek_zaw_nr))
        karta_do_zaplaty.dodaj(self._tabela_zaw_nr)
        karta_do_zaplaty.dodaj(_owin(pasek_usun_zaw_nr))
        karta_do_zaplaty.dodaj(_owin(pasek_zaplaty))
        karta_do_zaplaty.dodaj(_owin(pasek_cofniecia))
        pasek_identyfikator = QHBoxLayout()
        pasek_identyfikator.addWidget(self._przycisk_identyfikator)
        pasek_identyfikator.addStretch()
        karta_do_zaplaty.dodaj(_owin(pasek_identyfikator))
        karta_do_zaplaty.dodaj(self._werdykt_kosztu)

        karta_rachunkow = Karta("Rachunki i biała lista VAT")
        karta_rachunkow.dodaj(self._tabela_rachunkow)
        karta_rachunkow.dodaj(self._werdykt_rachunkow)
        karta_rachunkow.dodaj(self._przycisk_historia_rachunku)
        karta_gus_vies = Karta("Rejestry urzędowe: GUS i VIES")
        karta_gus_vies.dodaj(_owin(pasek_gus))
        karta_gus_vies.dodaj(_owin(pasek_vies))

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addWidget(karta_lista)
        uklad_tresci.addWidget(karta_do_zaplaty)
        uklad_tresci.addWidget(karta_rachunkow)
        uklad_tresci.addWidget(karta_gus_vies)

        # Cztery karty ze swoimi tabelami razem przerastają wysokość okna
        # (docelowo `1180 × 820`) —
        # ten sam powód i to samo lekarstwo co `screens/pulpit.py`: obszar
        # przewijania zamiast ucinania treści na dolnej krawędzi.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._przycisk_sprawdz.clicked.connect(self._sprawdz_nip)
        self._przycisk_odswiez.clicked.connect(self.odswiez)
        self._przycisk_sprawdz_rachunek.clicked.connect(self._sprawdz_rachunek)
        self._przycisk_zaw_nr.clicked.connect(self._zapisz_zaw_nr)
        self._przycisk_usun_zaw_nr.clicked.connect(self._usun_zaw_nr)
        self._przycisk_zaplata.clicked.connect(self._zapisz_zaplate)
        self._przycisk_cofnij_zaplate.clicked.connect(self._cofnij_zaplate)
        self._przycisk_komunikat_kosztu.clicked.connect(self._komunikat_kosztu)
        self._przycisk_identyfikator.clicked.connect(self._generuj_identyfikator)
        self._przycisk_historia_rachunku.clicked.connect(self._historia_rachunku)
        self._przycisk_sprawdz_gus.clicked.connect(self._sprawdz_gus)
        self._przycisk_sprawdz_vies.clicked.connect(self._sprawdz_vies)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_SPRAWDZ, self._blad)
        router.zarejestruj(_POL_DO_ZAPLATY, self._blad)
        router.zarejestruj(_POL_SPRAWDZ_RACHUNEK, self._blad)
        router.zarejestruj(_POL_ZAW_NR, self._blad)
        router.zarejestruj(_POL_ZAWIADOMIENIA, self._blad)
        router.zarejestruj(_POL_USUN_ZAW_NR, self._blad)
        router.zarejestruj(_POL_ZAPLATA_BEZ_RACHUNKU, self._blad)
        router.zarejestruj(_POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU, self._blad)
        router.zarejestruj(_POL_IDENTYFIKATOR_ZBIORCZY, self._blad)
        router.zarejestruj(_POL_KOMUNIKAT_KOSZTU, self._blad)
        router.zarejestruj(_POL_WIERSZE_KONTRAHENTOW, self._blad)
        router.zarejestruj(_POL_HISTORIA_RACHUNKU, self._blad)
        router.zarejestruj(_POL_LICZNIKI, self._blad)
        router.zarejestruj(_POL_ZAPLATY_DO_COFNIECIA, self._blad)
        router.zarejestruj(_POL_DODAJ, self._blad)

        router.zarejestruj(_POL_SPRAWDZ_GUS, self._blad)
        router.zarejestruj(_POL_SPRAWDZ_VIES, self._blad)

    def _odswiez_zawiadomienia_zaw_nr(self) -> None:
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAWIADOMIENIA,
            polecenia.pobierz_zawiadomienia_zaw_nr,
            opis="Zapisane zawiadomienia ZAW-NR",
        )

    def odswiez(self) -> None:
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_kontrahentow)
        self._odswiez_zawiadomienia_zaw_nr()
        prog = rejestr_regul.liczba_tekst(rejestr_regul.PRAWO_PRZEDS_PROG_TRANSAKCJI, date.today())
        self._kontekst.wyslij(
            self._watek,
            _POL_DO_ZAPLATY,
            polecenia.pobierz_do_zaplaty,
            data_platnosci=date.today(),
            opis=f"Faktury zakupu do zapłaty, próg sprawdzenia rachunku {prog} zł",
        )
        self._kontekst.wyslij(
            self._watek, _POL_WIERSZE_KONTRAHENTOW, polecenia.pobierz_wiersze_kontrahentow
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPLATY_DO_COFNIECIA,
            polecenia.pobierz_faktury_z_zaplata_bez_rachunku,
            opis="Zapłaty bez rachunku do cofnięcia",
        )
        self._kontekst.wyslij(
            self._watek,
            _POL_LICZNIKI,
            polecenia.pobierz_liczniki_bialej_listy,
            okres=date.today().strftime("%Y-%m"),
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści listy NATYCHMIAST. Odświeżenie
        zleca `OknoGlowne`, ale odpowiedź przyjdzie dopiero za chwilę —
        przez tę chwilę pod nazwą nowego podmiotu leżałyby dane
        poprzedniego.

        `_ustaw_do_zaplaty`/`_ustaw_rachunki` z PUSTĄ listą same
        w sobie wpisują zdanie „Brak faktur…"/„Żaden rachunek…" — trafna
        treść PO prawdziwym odświeżeniu, ale tu byłaby przedwczesnym,
        niezweryfikowanym twierdzeniem o NOWYM podmiocie (ten sam typ
        błędu co /: ekran ogłasza stan, zanim go sprawdził).
        Dlatego oba werdykty nadpisane na pusty tekst explicite, zamiast
        polegać na tym, co `_ustaw_*` ustawiłyby same — dokładnie tak,
        jak `EkranDokumenty._podmiot_zmieniony` czyści swoje etykiety do
        `""`, nie do gotowego zdania.

        Ten sam powód dotyczy `_status_bialej_listy` (stan 6): niedostępność
        MF stwierdzona dla POPRZEDNIEGO podmiotu nie jest prawdą o nowym —
        ekran jeszcze nic nie sprawdzał dla niego."""
        self._model.ustaw_wiersze(())
        self._ustaw_do_zaplaty(())
        self._ustaw_zawiadomienia_zaw_nr(())
        self._ustaw_zaplaty_do_cofniecia(())
        self._werdykt_do_zaplaty.setText("")
        self._werdykt_kosztu.setText("")
        self._ustaw_rachunki(())
        self._werdykt_rachunkow.setText("")
        self._etykieta_liczniki.setText("")
        # Ten sam powód: przełączenie podmiotu pokazuje TABELĘ (pustą, bez
        # twierdzenia), nie `_pusty_stan` — ekran jeszcze nic nie sprawdził
        # dla nowego podmiotu, więc „Brak zapisanych kontrahentów" byłoby
        # przedwczesne (wzorzec z `ksiegi_dziennik.py::_podmiot_zmieniony`).
        self._stos_lista.setCurrentWidget(self._tabela)
        self._ustaw_status_bialej_listy(None)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_sprawdzone,
            self._kafelek_ostrzezenie,
            self._kafelek_niesprawdzone,
        ):
            kafelek.ustaw_nieznana()
        #: bez tego, zlecenie w locie w chwili przełączenia zostawia
        # `_przycisk_sprawdz`/`_przycisk_odswiez`/`_przycisk_sprawdz_
        # rachunek` wyłączone NA ZAWSZE — zaległa odpowiedź ginie w
        # `przyjmij` w `_wynik_gotowy`/`_blad`, nic już ich nie
        # odblokuje. `_ustaw_zajety(False)` też przelicza
        # `_przycisk_historia_rachunku` z zaznaczenia, ale to jest
        # nadmiarowe wobec `_ustaw_rachunki` wyżej (już wyłączony,
        # bo tabela jest pusta) — nieszkodliwe, nie osobno warte gałęzi.
        self._ustaw_zajety(False)

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._model.ustaw_wiersze(wynik)  # type: ignore[arg-type]
            if wynik:
                self._stos_lista.setCurrentWidget(self._tabela)
            else:
                self._pusty_stan.ustaw(
                    STAN_INFORMACJA,
                    "pusty-dokumenty",
                    naglowek="Brak zapisanych kontrahentów",
                    opis="Sprawdź NIP powyżej, żeby dodać pierwszego.",
                )
                self._stos_lista.setCurrentWidget(self._pusty_stan)
            self._kafelek_lista.ustaw(str(self._model.rowCount()))
        elif id_polecenia == _POL_DO_ZAPLATY:
            self._banner_do_zaplaty.hide()
            self._ustaw_do_zaplaty(wynik)
        elif id_polecenia == _POL_WIERSZE_KONTRAHENTOW:
            self._ustaw_rachunki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LICZNIKI:
            self._pokaz_liczniki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_SPRAWDZ:
            self._ustaw_zajety(False)
            self._pokaz_wynik_sprawdzenia(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_SPRAWDZ_RACHUNEK:
            self._ustaw_zajety(False)
            self._pokaz_wynik_rachunku(wynik)
            self.odswiez()
        elif id_polecenia == _POL_ZAW_NR:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zawiadomienie ZAW-NR",
                "Zapisano złożenie ZAW-NR dla rachunku dostawcy.",
            )
            self._wyczysc_pola_faktury()
            self._komunikat_kosztu()
            # Tylko lista ZAW-NR: pełne odświeżenie przebudowałoby listę faktur i zgubiło wynik komunikatu kosztu.
            self._odswiez_zawiadomienia_zaw_nr()
        elif id_polecenia == _POL_ZAWIADOMIENIA:
            self._ustaw_zawiadomienia_zaw_nr(wynik)
        elif id_polecenia == _POL_USUN_ZAW_NR:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Usunięcie ZAW-NR",
                "Usunięto zawiadomienie ZAW-NR. Koszt wraca do oceny bez niego; powód został w dzienniku.",
            )
            self._pole_powod_usuniecia_zaw_nr.clear()
            self.odswiez()
        elif id_polecenia == _POL_ZAPLATA_BEZ_RACHUNKU:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zapłata bez rachunku",
                f"Zapisano zapłatę bez rachunku {formatuj_kwote(wynik)} zł za fakturę "  # type: ignore[arg-type]
                f"{self._faktura_zapisu_zaplaty}.",
            )
            self._wyczysc_pola_faktury()
            self.odswiez()
            self._pokaz_komunikat_kosztu_faktury(self._id_zapisu_zaplaty, self._faktura_zapisu_zaplaty)
        elif id_polecenia == _POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU:
            self._ustaw_zajety(False)
            cofnieta = cast(CofnietaZaplata, wynik)
            QMessageBox.information(
                self,
                "Cofnięcie zapłaty bez rachunku",
                f"Cofnięto zapłatę bez rachunku {formatuj_kwote(cofnieta.kwota)} zł za fakturę "
                f"{self._faktura_zapisu_zaplaty}. Powód został w dzienniku."
                + (f"\n{cofnieta.uwaga}" if cofnieta.uwaga else ""),
            )
            self.odswiez()
            self._pokaz_komunikat_kosztu_faktury(self._id_zapisu_zaplaty, self._faktura_zapisu_zaplaty)
        elif id_polecenia == _POL_ZAPLATY_DO_COFNIECIA:
            self._ustaw_zaplaty_do_cofniecia(wynik)
        elif id_polecenia == _POL_IDENTYFIKATOR_ZBIORCZY:
            self._ustaw_zajety(False)
            self._pokaz_wynik_identyfikatora(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_KOMUNIKAT_KOSZTU:
            self._pokaz_komunikat_kosztu(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_SPRAWDZ_GUS:
            self._ustaw_zajety(False)
            self._pokaz_wynik_gus(wynik)  # type: ignore[arg-type]
            self.odswiez()
        elif id_polecenia == _POL_DODAJ:
            self._ustaw_zajety(False)
            QMessageBox.information(self, "Dodanie kontrahenta", "Zapisano kartę kontrahenta.")
            self.odswiez()
        elif id_polecenia == _POL_SPRAWDZ_VIES:
            self._ustaw_zajety(False)
            self._pokaz_wynik_vies(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_HISTORIA_RACHUNKU:
            self._ustaw_zajety(False)
            self._pokaz_historie_rachunku(wynik)  # type: ignore[arg-type]

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_DO_ZAPLATY and self._banner_do_zaplaty.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        if id_polecenia in (
            _POL_SPRAWDZ,
            _POL_SPRAWDZ_RACHUNEK,
            _POL_ZAW_NR,
            _POL_ZAPLATA_BEZ_RACHUNKU,
            _POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU,
            _POL_HISTORIA_RACHUNKU,
            _POL_IDENTYFIKATOR_ZBIORCZY,
            _POL_SPRAWDZ_GUS,
            _POL_SPRAWDZ_VIES,
            _POL_DODAJ,
        ):
            self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_sprawdz.setEnabled(not zajety)
        self._przycisk_odswiez.setEnabled(not zajety)
        self._przycisk_sprawdz_rachunek.setEnabled(not zajety)
        self._przycisk_zaw_nr.setEnabled(not zajety)
        self._przycisk_usun_zaw_nr.setEnabled(not zajety)
        self._przycisk_zaplata.setEnabled(not zajety)
        self._przycisk_cofnij_zaplate.setEnabled(not zajety)
        self._przycisk_komunikat_kosztu.setEnabled(not zajety)
        self._przycisk_identyfikator.setEnabled(not zajety)
        self._przycisk_sprawdz_gus.setEnabled(not zajety)
        self._przycisk_sprawdz_vies.setEnabled(not zajety)
        self._przycisk_dodaj.setEnabled(not zajety)
        # WYŁĄCZNIE `enabled`, nigdy przemalowanie `_tabela_rachunkow` —
        # patrz `gui/README.md`, sekcja „Przemalowanie widgetu zależnego
        # od zaznaczenia".
        if zajety:
            self._przycisk_historia_rachunku.setEnabled(False)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._przycisk_historia_rachunku.setEnabled(
                self._zaznaczony_rachunek() is not None
            )
            self._zaslona.ukryj()

    def _sprawdz_nip(self) -> None:
        nip = self._pole_nip.text().strip()
        if not nip:
            QMessageBox.warning(self, "Brak danych", "Podaj NIP przed sprawdzeniem.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ,
            polecenia.sprawdz_kontrahenta,
            nip,
            date.today(),
            opis=f"Sprawdzenie kontrahenta {nip} na białej liście VAT",
        )

    def _pokaz_wynik_sprawdzenia(self, wynik: WynikWeryfikacji) -> None:
        self._ustaw_status_bialej_listy(wynik.blad)
        if wynik.blad:
            # Stan 6, NIE stan 5 i NIE „nieznaleziony": usługa MF nie
            # odpowiedziała, więc program nie wie NIC o tym NIP-ie — ani
            # że figuruje, ani że nie figuruje. Dawny tekst wpisywał tu
            # "NIEZNALEZIONY", czyli twierdzenie, na które zapytanie w
            # ogóle nie odpowiedziało (patrz `_ustaw_status_bialej_listy`).
            tresc = f"NIP {wynik.nip}: NIE SPRAWDZONO — biała lista VAT jest niedostępna."
        elif wynik.znaleziony:
            tresc = (
                f"NIP {wynik.nip}: {wynik.nazwa} — status VAT: {wynik.status_vat} "
                f"(sprawdzono {wynik.data_sprawdzenia.isoformat()})"
            )
        else:
            tresc = f"NIP {wynik.nip}: NIEZNALEZIONY na białej liście VAT."
        for ostrzezenie in wynik.ostrzezenia:
            tresc += f"\nOSTRZEŻENIE: {ostrzezenie}"
        QMessageBox.information(self, "Wynik sprawdzenia", tresc)

    def _dodaj_kontrahenta(self) -> None:
        """Ręczna karta kontrahenta: ta sama usługa co `kontrahenci dodaj` i strona."""
        dialog = _DodajKontrahentaDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.zapisz_kontrahenta,
            nip=dialog.nip(),
            nazwa=dialog.nazwa(),
            adres=dialog.adres(),
            opis="Ręczna karta kontrahenta.",
        )

    def _sprawdz_gus(self) -> None:
        nip = self._pole_nip_gus.text().strip()
        if not nip:
            QMessageBox.warning(self, "Brak danych", "Podaj NIP przed sprawdzeniem w GUS.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ_GUS,
            polecenia.sprawdz_kontrahenta_gus,
            nip,
            srodowisko=self._srodowisko_gus.currentText(),
            opis=f"Sprawdzenie kontrahenta {nip} w REGON (GUS)",
        )

    def _sprawdz_vies(self) -> None:
        kod = self._pole_kod_vat.text().strip()
        if not kod:
            QMessageBox.warning(self, "Brak danych", "Podaj kod VAT UE przed sprawdzeniem w VIES.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ_VIES,
            polecenia.sprawdz_vies_kontrahenta,
            kod,
            opis=f"Sprawdzenie numeru {kod} w VIES",
        )

    def _pokaz_wynik_gus(self, wynik: WynikGus) -> None:
        if wynik.blad:
            # Ta sama zasada co przy białej liście: brak odpowiedzi nie jest
            # „nieznaleziony". Rejestr nie odpowiedział, więc program nie wie
            # o tym NIP-ie nic.
            tresc = (
                f"NIP {wynik.nip}: NIE SPRAWDZONO — rejestr REGON (GUS) nie odpowiedział.\n"
                f"{wynik.blad}"
            )
        elif wynik.znaleziony:
            tresc = (
                f"NIP {wynik.nip}: {wynik.nazwa}\n"
                f"REGON: {wynik.regon or '-'}\n"
                f"Adres: {wynik.adres or '-'}"
            )
        else:
            tresc = f"NIP {wynik.nip}: NIEZNALEZIONY w rejestrze REGON (GUS)."
        if wynik.zakonczona_dnia:
            tresc += (
                f"\nDziałalność zakończona {wynik.zakonczona_dnia}: nic nie zapisano do cache kontrahentów."
            )
        if wynik.srodowisko == SRODOWISKO_TEST:
            tresc += "\nDane testowe: nic nie zapisano do cache kontrahentów."
        QMessageBox.information(
            self,
            "Wynik sprawdzenia w GUS",
            f"Środowisko: {wynik.srodowisko}.\n{tresc}",
        )

    def _pokaz_wynik_vies(self, wynik: WynikVies) -> None:
        # `komunikat` (kontrahenci.vies) niesie w całości stan (także odmowę
        # i awarię) i instrukcję przed wystawieniem faktury — jak przy
        # rachunku, bez skracania do jednego słowa.
        tresc = wynik.komunikat
        if wynik.nazwa:
            tresc = f"Nazwa: {wynik.nazwa}\n{tresc}"
        QMessageBox.information(self, "Wynik sprawdzenia w VIES", tresc)

    def _ustaw_status_bialej_listy(self, blad: str | None) -> None:
        """Stan 6 (usługa zewnętrzna niedostępna): biała lista MF jest odpytywana
        WYŁĄCZNIE tu i w `_sprawdz_rachunek` (dwa różne adresy tego samego
        `wykazpodatnikowvat.mf.gov.pl`) — żadne inne dane tego ekranu (lista kontrahentów
        z cache, „Do zapłaty", „Rachunki i biała lista VAT", historia
        weryfikacji) nie idą przez sieć, więc pozostają widoczne i aktualne
        NIEZALEŻNIE od tego, czy MF odpowiada. Ta etykieta jest jedynym
        TRWAŁYM śladem awarii — okno dialogowe z wynikiem znika po
        kliknięciu OK, a właściciel ma wiedzieć o niedostępności także PO
        jego zamknięciu, nie tylko w chwili, gdy je czyta.

        Przycisków sprawdzania CELOWO nie wyłączam na stałe po awarii:
        `kontrahenci.bialalista` (docstring modułu) ma zasadę „weryfikacja
        ma ostrzegać, nie blokować" — trwałe zablokowanie przycisku po
        jednej nieudanej próbie odebrałoby możliwość ponowienia w chwili,
        gdy usługa wróci, i byłoby dokładnie tym twardym stopem, którego
        moduł domenowy jawnie unika."""
        if blad:
            self._status_bialej_listy.setText(
                "Biała lista VAT (Ministerstwo Finansów) jest niedostępna: "
                f"{blad}\n"
                "Dane kontrahentów i rachunków widoczne niżej pochodzą z "
                "lokalnego zapisu i pozostają aktualne — nie zależą od tej usługi."
            )
        else:
            self._status_bialej_listy.setText("")

    def _ustaw_do_zaplaty(self, pozycje) -> None:
        self._platnosci_do_zaplaty = list(pozycje)
        self._pozycje_do_zaplaty = [p.faktura for p in pozycje]
        # Komunikat dotyczy faktury z dawnego zaznaczenia; po odświeżeniu listy znika.
        self._werdykt_kosztu.setText("")
        zbiorcze: dict[str, str] = {}
        for platnosc in self._platnosci_do_zaplaty:
            zbiorczy = platnosc.przelew_zbiorczy
            if zbiorczy is not None:
                zbiorcze.setdefault(
                    platnosc.faktura.sprzedawca_nip,
                    f"Przelew za wszystkie faktury z listy od dostawcy NIP {platnosc.faktura.sprzedawca_nip}: "
                    f"tytuł „{zbiorczy.tytul}”. {zbiorczy.zdanie}",
                )
        self._etykieta_zbiorcze.setText("\n".join(zbiorcze.values()))
        self._tabela_do_zaplaty.setRowCount(len(self._pozycje_do_zaplaty))
        # Po przebudowie listy stare zaznaczenie wskazywałoby inną fakturę na tym samym numerze wiersza.
        self._tabela_do_zaplaty.clearSelection()
        for nr, platnosc in enumerate(self._platnosci_do_zaplaty):
            pozycja = platnosc.faktura
            komorki = (
                pozycja.numer_faktury,
                pozycja.sprzedawca_nazwa,
                # Faktura bez NIP sprzedawcy (import usług, WNT) zostaje na liście z pustą komórką.
                pozycja.sprzedawca_nip or "",
                pozycja.opis_brutto,
                pozycja.data_wystawienia,
                platnosc.tekst_tytulu,
                " ".join(
                    czesc
                    for czesc in (platnosc.komunikat_mpp or "", *(f"UWAGA: {o}" for o in platnosc.ostrzezenia))
                    if czesc
                ),
                f"{platnosc.obowiazek_108g.zdanie} {platnosc.oznaczenie_sprawdzenia}",
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela_do_zaplaty.setItem(nr, kolumna, QTableWidgetItem(tekst))
        if not self._pozycje_do_zaplaty:
            self._werdykt_do_zaplaty.setText(
                "Żadna faktura zakupu nie czeka na zapłatę."
            )
        else:
            self._werdykt_do_zaplaty.setText("")

    def _ustaw_zaplaty_do_cofniecia(self, faktury) -> None:
        self._faktury_do_cofniecia = list(faktury)
        self._combo_cofniecia.clear()
        for faktura in self._faktury_do_cofniecia:
            self._combo_cofniecia.addItem(
                f"{faktura.numer_faktury}, {faktura.sprzedawca_nazwa}, zapłata {faktura.data_ostatniej.isoformat()} "
                f"{formatuj_kwote(faktura.kwota_ostatniej)} zł"
            )

    def _sprawdz_rachunek(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        if pozycja is None:
            QMessageBox.warning(
                self,
                "Nie wybrano faktury",
                "Zaznacz fakturę z listy do zapłaty, zanim sprawdzisz rachunek.",
            )
            return
        if not pozycja.sprzedawca_nip:
            QMessageBox.warning(
                self,
                "Brak NIP sprzedawcy",
                "Faktura nie ma NIP sprzedawcy, więc jej rachunku nie sprawdza się w wykazie.",
            )
            return
        rachunek = self._pole_rachunek.text().strip()
        if not rachunek:
            QMessageBox.warning(
                self,
                "Brak numeru rachunku",
                "Wpisz numer rachunku z faktury — wykaz odpowiada o KONKRETNY "
                "numer, na który ma iść przelew.",
            )
            return

        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SPRAWDZ_RACHUNEK,
            polecenia.sprawdz_rachunek_dostawcy,
            pozycja.sprzedawca_nip,
            rachunek,
            faktura_zakupu_id=pozycja.faktura_zakupu_id,
            kwota=pozycja.brutto_pln,
            opis=(
                "Sprawdzenie rachunku dostawcy przed zapłatą faktury "
                f"{pozycja.numer_faktury}"
            ),
        )

    def _zaznaczona_pozycja(self):
        """Jedyna zaznaczona faktura z listy „Do zapłaty”, albo `None`. Bieżący wiersz to nie zaznaczenie, a przy
        kilku zaznaczonych nie wiadomo, o którą fakturę chodzi, więc program nie wybiera za użytkownika."""
        wiersze = {indeks.row() for indeks in self._tabela_do_zaplaty.selectionModel().selectedRows()}
        if len(wiersze) != 1:
            return None
        (wiersz,) = wiersze
        if wiersz >= len(self._pozycje_do_zaplaty):
            return None
        return self._pozycje_do_zaplaty[wiersz]

    def _wyczysc_pola_faktury(self) -> None:
        """Pola zapisów dotyczą jednej faktury: po zapisie albo zmianie zaznaczenia nie mogą przejść na inną."""
        self._werdykt_kosztu.setText("")
        self._pole_rachunek.clear()
        self._data_zaw_nr.wyczysc_wybor()
        self._pole_kwota_zaplaty.clear()
        self._data_zaplaty.wyczysc_wybor()

    def _ustaw_zawiadomienia_zaw_nr(self, wpisy) -> None:
        self._tabela_zaw_nr.setRowCount(0)
        for wiersz, wpis in enumerate(wpisy):
            self._tabela_zaw_nr.insertRow(wiersz)
            komorki = (str(wpis.id), wpis.nip, wpis.rachunek, wpis.data_zlozenia.isoformat())
            for kolumna, tekst in enumerate(komorki):
                self._tabela_zaw_nr.setItem(wiersz, kolumna, QTableWidgetItem(tekst))

    def _usun_zaw_nr(self) -> None:
        wiersz = self._tabela_zaw_nr.currentRow()
        if wiersz < 0:
            QMessageBox.warning(
                self,
                "Nie wybrano wpisu",
                "Zaznacz zawiadomienie ZAW-NR z listy, zanim je usuniesz.",
            )
            return
        powod = self._pole_powod_usuniecia_zaw_nr.text().strip()
        if not powod:
            QMessageBox.warning(
                self,
                "Brak powodu",
                "Wpisz, dlaczego usuwasz zawiadomienie ZAW-NR; powód zostaje w dzienniku.",
            )
            return
        pozycja_numeru = self._tabela_zaw_nr.item(wiersz, 0)
        if pozycja_numeru is None:
            return
        numer = int(pozycja_numeru.text())
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_ZAW_NR,
            polecenia.usun_zawiadomienie_zaw_nr,
            numer,
            powod,
            opis=f"Usunięcie ZAW-NR nr {numer}",
        )

    def _zapisz_zaw_nr(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        if pozycja is None:
            QMessageBox.warning(
                self,
                "Nie wybrano faktury",
                "Zaznacz fakturę z listy do zapłaty, zanim zapiszesz ZAW-NR.",
            )
            return
        rachunek = self._pole_rachunek.text().strip()
        if not rachunek:
            QMessageBox.warning(
                self,
                "Brak numeru rachunku",
                "Wpisz numer rachunku, na który zapłacono, w polu nad przyciskiem "
                "„Sprawdź rachunek”.",
            )
            return
        dzien = self._data_zaw_nr.wartosc()
        if dzien is None:
            QMessageBox.warning(self, "Brak daty", "Wybierz datę złożenia ZAW-NR.")
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAW_NR,
            polecenia.zapisz_zawiadomienie_zaw_nr,
            pozycja.sprzedawca_nip,
            rachunek,
            dzien,
            opis=f"Zapis ZAW-NR dla rachunku dostawcy faktury {pozycja.numer_faktury}",
        )

    def _zapisz_zaplate(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        if pozycja is None:
            QMessageBox.warning(
                self,
                "Nie wybrano faktury",
                "Zaznacz fakturę z listy do zapłaty, zanim zapiszesz zapłatę.",
            )
            return
        dzien = self._data_zaplaty.wartosc()
        if dzien is None:
            QMessageBox.warning(self, "Brak daty", "Wybierz datę zapłaty gotówką.")
            return
        self._faktura_zapisu_zaplaty = pozycja.numer_faktury
        self._id_zapisu_zaplaty = pozycja.faktura_zakupu_id
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPLATA_BEZ_RACHUNKU,
            polecenia.zapisz_zaplate_bez_rachunku,
            pozycja.faktura_zakupu_id,
            dzien,
            self._pole_kwota_zaplaty.text().strip(),
            opis=f"Zapis zapłaty gotówką za fakturę {pozycja.numer_faktury}",
        )

    def _cofnij_zaplate(self) -> None:
        indeks = self._combo_cofniecia.currentIndex()
        if indeks < 0:
            QMessageBox.warning(
                self,
                "Nie ma czego cofnąć",
                "Nie ma faktury z zapłatą bez rachunku do cofnięcia.",
            )
            return
        pozycja = self._faktury_do_cofniecia[indeks]
        # Cofnięcie usuwa wpis z ewidencji, więc powód pada w tym samym oknie, zanim cokolwiek pojedzie do usługi.
        powod, ok = QInputDialog.getText(
            self,
            "Cofnij zapłatę bez rachunku",
            f"Cofniesz zapłatę gotówką z {pozycja.data_ostatniej.isoformat()} w kwocie "
            f"{formatuj_kwote(pozycja.kwota_ostatniej)} zł za fakturę {pozycja.numer_faktury}. Wpis znika z ewidencji; "
            "w dzienniku zostaje jego dawny stan i powód. Powód:",
        )
        if not ok or not powod.strip():
            return
        self._faktura_zapisu_zaplaty = pozycja.numer_faktury
        self._id_zapisu_zaplaty = pozycja.faktura_zakupu_id
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_COFNIJ_ZAPLATE_BEZ_RACHUNKU,
            potwierdzone_w_dialogu(self._watek, polecenia.cofnij_zaplate_bez_rachunku),
            pozycja.faktura_zakupu_id,
            pozycja.wpis_id,
            powod.strip(),
            opis=f"Cofnięcie zapłaty gotówką za fakturę {pozycja.numer_faktury}",
        )

    def _pokaz_wynik_identyfikatora(self, wynik: WygenerowanyIdentyfikator) -> None:
        QMessageBox.information(
            self,
            "Identyfikator zbiorczy KSeF",
            f"Identyfikator zbiorczy: {wynik.identyfikator}\n"
            f"Obejmuje {len(wynik.nr_ksef)} faktur. Dowód: wpis ksef_identyfikator_zbiorczy_wygenerowany "
            "w dzienniku zdarzeń. Tytuł przelewu za te faktury bierze teraz ten identyfikator.",
        )

    def _generuj_identyfikator(self) -> None:
        """Identyfikator zbiorczy KSeF dla zaznaczonych faktur jednego dostawcy: ta sama usługa co
        `ksef identyfikator-zbiorczy`. Zestaw odrzucany przed zleceniem (jeden dostawca, co najmniej
        dwie faktury); wysyłka jest nieodwracalna, więc najpierw pytanie o potwierdzenie."""
        wiersze = sorted({indeks.row() for indeks in self._tabela_do_zaplaty.selectionModel().selectedRows()})
        pozycje = [self._pozycje_do_zaplaty[w] for w in wiersze if w < len(self._pozycje_do_zaplaty)]
        if len(pozycje) < 2:
            QMessageBox.warning(
                self, "Za mało faktur", "Zaznacz co najmniej dwie faktury jednego dostawcy."
            )
            return
        if len({p.sprzedawca_nip for p in pozycje}) != 1:
            QMessageBox.warning(
                self,
                "Różni dostawcy",
                "Identyfikator zbiorczy wystawia jeden sprzedawca. Zaznacz faktury jednego dostawcy.",
            )
            return
        srodowisko = self._stan.ksef_srodowisko
        odpowiedz = QMessageBox.question(
            self,
            "Identyfikator zbiorczy KSeF",
            f"Wygenerować identyfikator zbiorczy dla {len(pozycje)} faktur dostawcy "
            f"{pozycje[0].sprzedawca_nazwa} w KSeF ({srodowisko})?\n"
            "Wysyłka do KSeF jest nieodwracalna.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_IDENTYFIKATOR_ZBIORCZY,
            potwierdzone_w_dialogu(self._watek, polecenia.wykonaj_ksef_identyfikator_zbiorczy),
            faktury_zakupu_ids=tuple(p.faktura_zakupu_id for p in pozycje),
            srodowisko=srodowisko,
            opis=f"Identyfikator zbiorczy KSeF dla {len(pozycje)} faktur ({srodowisko})",
        )

    def _komunikat_kosztu(self) -> None:
        pozycja = self._zaznaczona_pozycja()
        if pozycja is None:
            QMessageBox.warning(
                self,
                "Nie wybrano faktury",
                "Zaznacz fakturę z listy do zapłaty, zanim poprosisz o komunikat kosztu.",
            )
            return
        self._pokaz_komunikat_kosztu_faktury(pozycja.faktura_zakupu_id, pozycja.numer_faktury)

    def _pokaz_komunikat_kosztu_faktury(self, faktura_zakupu_id: int, numer: str) -> None:
        """Komunikat kosztu dla faktury z podanym id, nie dla zaznaczenia: po odświeżeniu listy zaznaczenia już nie ma."""
        self._numer_kosztu = numer
        self._kontekst.wyslij(
            self._watek,
            _POL_KOMUNIKAT_KOSZTU,
            polecenia.komunikat_kosztu_faktury,
            faktura_zakupu_id,
            opis=f"Komunikat kosztu faktury {numer}",
        )

    def _pokaz_komunikat_kosztu(self, wynik: KomunikatKosztu) -> None:
        self._werdykt_kosztu.setText(f"Koszt faktury {self._numer_kosztu}: {wynik.tekst}")

    def _pokaz_wynik_rachunku(self, wynik) -> None:
        """Komunikat idzie na ekran W CAŁOŚCI — niesie instrukcję ZAW-NR
        (siedem dni od zlecenia przelewu) i identyfikator zapytania, czyli
        jedyny dowód sprawdzenia, jaki zostanie za rok. Skrócenie go do
        „rachunek niepoprawny" zabrałoby właścicielowi i wykonalny krok, i
        dowód.

        `wynik.komunikat` (`kontrahenci.bialalista.WynikRachunku`) już
        rozróżnia trzy stany (`blad`/`przypisany=False`/`przypisany=True`)
        słowem — to jest stan 6 zaadresowany PRZEZ WARSTWĘ DOMENY, nie
        wymaga tu żadnej gałęzi. `_ustaw_status_bialej_listy` dokłada
        wyłącznie TRWAŁY ślad tej samej awarii — patrz jej docstring."""
        self._ustaw_status_bialej_listy(wynik.blad)
        QMessageBox.information(self, "Wynik sprawdzenia rachunku", wynik.komunikat)

    # ---: Rachunki i biała lista VAT ---

    def _ustaw_rachunki(self, wiersze: tuple[WierszKontrahenta, ...]) -> None:
        """`wiersze` to `tuple[WierszKontrahenta, ...]` — spłaszczane tu
        do jednego wiersza tabeli na parę (kontrahent, rachunek).
        Kontrahent bez ANI JEDNEGO sprawdzonego rachunku (`rachunki ==
        `) świadomie NIE dostaje wiersza-zaślepki — sekcja pokazuje to,
        co program już sprawdził, nie każdego kontrahenta z kartoteki
        (ograniczenie odnotowane, nie przeoczone)."""
        self._wiersze_rachunkow = [
            (kontrahent.nip, kontrahent.nazwa or "", rachunek.rachunek)
            for kontrahent in wiersze
            for rachunek in kontrahent.rachunki
        ]
        self._tabela_rachunkow.setRowCount(len(self._wiersze_rachunkow))
        indeks = 0
        for kontrahent in wiersze:
            for rachunek in kontrahent.rachunki:
                komorki = (
                    kontrahent.nip,
                    kontrahent.nazwa or "",
                    rachunek.rachunek,
                    _etykieta_stanu_rachunku(rachunek.stan),
                    rachunek.data_sprawdzenia,
                )
                for kolumna, tekst in enumerate(komorki):
                    self._tabela_rachunkow.setItem(indeks, kolumna, QTableWidgetItem(tekst))
                indeks += 1

        if not self._wiersze_rachunkow:
            self._werdykt_rachunkow.setText(
                "Żaden rachunek żadnego kontrahenta nie został jeszcze sprawdzony "
                "na białej liście VAT."
            )
        else:
            self._werdykt_rachunkow.setText("")
        # Zaznaczenie zawsze ginie po pełnej przebudowie (bez restauracji
        # po id) — świadomie: ta tabela nie steruje ŻADNĄ dalszą kaskadą
        # (patrz docstring modułu), jedyny skutek zaznaczenia to `enabled`
        # jednego przycisku, więc odtwarzanie go tu byłoby złożonością bez
        # pokrycia w ryzyku (patrz `gui/README.md`, „Przemalowanie widgetu
        # zależnego od zaznaczenia" — reguła dotyczy KASKAD, nie tego).
        self._selekcja_rachunku_zmieniona()

    def _pokaz_liczniki(self, liczniki: tuple[int, int, int]) -> None:
        sprawdzone, ostrzezenie, niesprawdzone = liczniki
        self._kafelek_sprawdzone.ustaw(str(sprawdzone))
        self._kafelek_ostrzezenie.ustaw(str(ostrzezenie))
        self._kafelek_niesprawdzone.ustaw(str(niesprawdzone))
        okres = date.today().strftime("%Y-%m")
        self._etykieta_liczniki.setText(
            f"Biała lista VAT ({okres}, faktury od progu ustawowego): "
            f"sprawdzone {sprawdzone}, ostrzeżenie {ostrzezenie}, "
            f"niesprawdzone {niesprawdzone}."
        )

    def _zaznaczony_rachunek(self) -> tuple[str, str, str] | None:
        indeksy = self._tabela_rachunkow.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        if wiersz >= len(self._wiersze_rachunkow):
            return None
        return self._wiersze_rachunkow[wiersz]

    def _selekcja_rachunku_zmieniona(self) -> None:
        self._przycisk_historia_rachunku.setEnabled(self._zaznaczony_rachunek() is not None)

    def _historia_rachunku(self) -> None:
        wybor = self._zaznaczony_rachunek()
        if wybor is None:
            return
        nip, _nazwa, rachunek = wybor
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_HISTORIA_RACHUNKU,
            polecenia.pobierz_historie_weryfikacji_rachunku,
            nip=nip,
            rachunek=rachunek,
        )

    def _pokaz_historie_rachunku(self, historia: tuple[WpisWeryfikacji, ...]) -> None:
        if not historia:
            QMessageBox.information(
                self, "Historia weryfikacji", "Brak wpisów historii dla tego rachunku."
            )
            return
        tresc = []
        for wpis in historia:
            if wpis.przypisany is None:
                stan = f"BŁĄD zapytania: {wpis.blad or 'nieznany'}"
            elif wpis.przypisany:
                stan = "w wykazie (zweryfikowany)"
            else:
                stan = "POZA wykazem"
            linia = f"{wpis.data_sprawdzenia}  {stan}"
            if wpis.request_id:
                linia += f"\n    request_id: {wpis.request_id}"
            tresc.append(linia)
        QMessageBox.information(self, "Historia weryfikacji", "\n\n".join(tresc))
