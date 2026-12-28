"""Ekran-katalog „Księgowość > Remanenty".

Wejście (przyciski „Wpisz remanent początkowy…" / „…końcowy…") jest
też na ekranie `Zamknięcia`; ten moduł jest KATALOGIEM: dwa kafle,
tabela wierszy roku, panel prawy z pozycjami spisu i eksport.

## Czego ten ekran świadomie NIE MA — i dlaczego

Element bez pokrycia w schemacie nie wchodzi. Nie ma tu:

* **kolumny `Status` (Szkic / Zamknięty)** — tabela `remanent` (migracja
  `0003`) nie ma kolumny statusu; remanent powstaje jednym zapisem razem
  z wpisem KPiR, stanu pośredniego program nie zna;
* **typu „Okresowy"** — `CHECK (typ IN ('poczatkowy','koncowy'))`
  odrzuci taki wiersz, więc nie ma też kafla „Remanent bieżący":
  „bieżący" nie jest typem, który zna baza. Kafle nazywają się
  „Remanent początkowy" i „Remanent końcowy";
* **kolumny `Wpływ na dochód`** — korekta remanentowa (art. 24 ust. 2
  ustawy o PIT) jest wielkością ROCZNĄ, liczącą oba remanenty razem;
  przypisanie jej pojedynczemu wierszowi byłoby wartością zastępczą
  (zasada programu). Liczy ją `podatki.pit36l_roczny`, pokazuje ekran
  `Podatki i deklaracje > Rozliczenie roczne`;
* **znacznika „Zmodyfikowany … przez AD"** — nie ma ani kolumny
  modyfikacji, ani użytkownika (wielouserowość jest poza zakresem).
  Panel pokazuje samo `utworzono_ts`;
* **paska `Filtry` / `Widok podstawowy` / menu `⋯`** — nie ma dla nich
  ustalonej zawartości.

## DECYZJA PROJEKTOWA: czy pole wyszukiwania na tym ekranie ma sens?

Stanu 4 („Pusty po filtrze", zdanie „Żaden remanent nie pasuje
do wyszukiwania.") tu nie ma — bo nie ma też samego wyszukiwania.
Rocznie są najwyżej DWA wiersze (`UNIQUE (rok, typ)` migracji `0003`),
więc pasek „Szukaj po dacie lub typie..." filtrowałby zbiór
dwuelementowy; nie wiadomo, czy pole wyszukiwania w ogóle ma sens.

Dopóki kwestia jest otwarta, ekran nie ma pola wyszukiwania ANI stanu 4 —
zbudowanie pustego pola „na zapas" wprowadziłoby stan, którego nie da się
osiągnąć sensownie, i kazałoby testom udawać, że go sprawdzają.

## Dwa przyciski zamiast jednego `+ Nowy remanent`

Domena zna DWIE różne operacje o różnych
warunkach (`zapisz_remanent_poczatkowy` — musi być pozycją nr 1 księgi;
`zapisz_remanent_koncowy` — wyłącznie 31.12, koryguje dochód roczny).
Ktoś musi rozstrzygnąć, który to remanent — inaczej ekran
podejmowałby decyzję księgową, czego mu nie wolno. Rozwiązaniem są DWA
jawnie nazwane przyciski — `+ Nowy remanent — początkowy…` i
`+ Nowy remanent — końcowy…`. To jest dokładnie to samo pytanie, zadane
o jeden klik wcześniej: właściciel wybiera operację nazwaną, zamiast
wchodzić w dialog, który musiałby zgadywać albo pytać drugi raz. Efekt
uboczny jest pożądany: każdy z przycisków może osobno pokazać SWÓJ powód
blokady (stany 7-9), czego jeden wspólny przycisk nie potrafi.

## Dialogi wpisu są WSPÓŁDZIELONE z ekranem Zamknięcia — tymczasowo

`_RemanentPoczatkowyDialog`, `_RemanentKoncowyDialog` i druga brama
`_PotwierdzRemanentDialog` mieszkają w `gui/screens/zamkniecia.py` i są tu używane PRZEZ MODUŁ (`ekran_zamkniecia._Remanent…`),
nie przez `from … import` prywatnych nazw. To jest stan przejściowy, nie
docelowy: właściwym miejscem tych trzech klas jest wspólny moduł
`gui/dialogi_remanentu.py`, z którego korzystałyby oba ekrany. Wydzielenie
go jest poza zakresem tego ekranu
Powtarzamy tu przebieg
`EkranZamkniecia._wpisz_remanent_poczatkowy`/`_wpisz_remanent_koncowy`
co do kroku, razem z drugą bramą — ekran-katalog nie może być łagodniejszy
niż ekran, z którego przyszła ta sama operacja.

## Dziewięć stanów

1. **Ładowanie** — `_pokaz` ustawia „Wczytywanie remanentów…", zeruje
   tabelę, kafle pokazują `—`, przyciski wyłączone (`_ustaw_zajety(True)`).
2. **Dane** — `_pokaz_dane`: kafle, tabela czterech kolumn, panel prawy
   po zaznaczeniu wiersza (`_wiersz_wybrany` → `_POL_POZYCJE`).
3. **Pusty pierwotny** — `_zdanie_stanu_pustego`: brak początkowego →
   „Brak remanentu początkowego dla roku {rok} — bez niego nie da się
   zamknąć roku."; początkowy jest, końcowego nie → „Brak remanentu
   końcowego (spis na 31.12)." Kafel bez remanentu pokazuje `—`, NIGDY
   `0,00 zł` (`_tekst_kafla`): brak spisu to co innego niż spis o wartości
   zero, który jest dopuszczalny.
4. **Pusty po filtrze** — ŚWIADOMIE POMINIĘTY, patrz „DECYZJA
   WŁAŚCICIELA" wyżej.
5. **Błąd odczytu** — `_blad`: jedno okno przez `RouterBledow` plus
   „Nie udało się wczytać remanentów." w miejsce tabeli; stan sprzed
   błędu (kafle, wiersze, panel) ZNIKA, żeby nie czytał się jako
   aktualny — wzorzec `kontrola_miesiaca._blad`.
6. **Usługa zewnętrzna niedostępna** — **NIE DOTYCZY**, i to nie z braku
   czasu: remanent jest spisem WŁASNYM podatnika (art. 24 ust. 2 ustawy o
   PIT). Żadna usługa zewnętrzna go nie dostarcza ani nie potwierdza —
   nie ma czego zgłaszać jako niedostępne.
7. **Blokada regulaminowa** — `RemanentyRoku.blokada_poczatkowy` /
   `.blokada_koncowy` (zdania przepisane z `kpir.model`) trafiają na
   `setToolTip` przycisku ORAZ do widocznego na ekranie
   `_etykieta_blokad`. Samo wyszarzenie przycisku nie jest tu dozwolone —
   powód musi być czytelny bez najeżdżania myszą.
8. **Okres zamknięty** — `RemanentyRoku.rok_zamkniety` daje oba
   `blokada_*` (adapter), więc oba przyciski zapisu gasną z powodem, a
   tabela i panel zostają CZYTELNE — rok zamknięty to nie jest brak
   danych.
9. **Brak reguły albo konfiguracji** — `RemanentyRoku.brak_eksportu`:
   zapis remanentu wyłączony zdaniem „Brak katalogu eksportu — remanent
   zmienia księgę, więc nie zapisze się bez eksportu audytowego."
   `podatki.brak_reguly` tu nie występuje (remanent nie potrzebuje modułu
   stawek na rok).

Ten ekran NIE zamyka roku, nie liczy dochodu ani korekty remanentowej,
nie pokazuje środków trwałych i nie edytuje zapisanego remanentu —
schemat nie ma dla tego drogi."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGroupBox,
    QLineEdit,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.screens import zamkniecia as ekran_zamkniecia
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.gui.zakonczenie_dzialalnosci import SekcjaPrzeksztalcenia, SekcjaZakonczenia

_POL_LISTA = "remanenty_lista"
_POL_POZYCJE = "remanenty_pozycje"
_POL_EKSPORT = "remanenty_eksport"
_POL_ZAPISZ_POCZATKOWY = "remanenty_zapisz_poczatkowy"
_POL_ZAPISZ_KONCOWY = "remanenty_zapisz_koncowy"
_POL_ZAPISZ_MIESIECZNY = "remanenty_zapisz_miesieczny"
_POL_WYCOFAJ_MIESIECZNY = "remanenty_wycofaj_miesieczny"

#: Bez `Status` i bez `Wpływ na dochód` — patrz docstring modułu.
_KOLUMNY = ("Data", "Typ", "Liczba pozycji", "Wartość")

# pełne etykiety („Nazwa towaru",
#: „Cena jednostkowa") nie mieszczą się w ~290 px, jakie ma panel prawy —
#: patrz komentarz przy `naglowek_pozycji` niżej. Skrócone tu, żeby
#: NAGŁÓWEK zawsze pokazywał pełne słowo (bez wielokropka w środku), nie
#: żeby zaoszczędzić miejsce kosztem czytelności.
_KOLUMNY_POZYCJI = (
    "Lp.",
    "Towar",
    "Il.",
    "J.m.",
    "Cena",
    "Wart.",
    "Zbiór",
)

#: Stan 3: kafel bez remanentu pokazuje TEN znak, nigdy „0,00 zł".
_BRAK = "—"

_ZACHETA_PANELU = "Wybierz remanent, żeby zobaczyć szczegóły."

#: Stan 9 dla samego eksportu. Zdanie stanu 9 mówi o ZAPISIE remanentu
#: („remanent zmienia księgę…"), a `polecenia.eksportuj_remanenty` też
#: woła `cfg.sciezka("eksport")` i bez niej rzuciłaby `KeyError` po
#: kliknięciu. Przycisk gaśnie więc z własnym, prawdziwym powodem zamiast
#: cudzym zdaniem o księdze albo zamiast błędu po fakcie.
_BRAK_EKSPORTU_DLA_PRZYCISKU = (
    "Brak katalogu eksportu — nie ma dokąd zapisać pliku z remanentami."
)


class EkranRemanenty(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._dane: polecenia.RemanentyRoku | None = None

        # `naglowek_ekranu` zamiast `<h2>` — patrz
        # docstring w `powloka.py` (rola martwa pod tekstem bogatym).
        self._naglowek = naglowek_ekranu("Księgowość — Remanenty")

        # --- rok z nagłówka: pole tylko do odczytu, ustawia je `ustaw_rok` z `OknoGlowne` ---
        self._pole_rok = QSpinBox()
        self._pole_rok.setRange(2000, 2100)
        self._pole_rok.setValue(date.today().year)
        self._pole_rok.setEnabled(False)
        self._pole_rok.setToolTip("Rok podatkowy z nagłówka programu. Zmienia się w pasku górnym, nie tutaj.")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_rok = QHBoxLayout()
        pasek_rok.addWidget(QLabel("Rok:"))
        pasek_rok.addWidget(self._pole_rok)
        pasek_rok.addWidget(self._przycisk_pokaz)
        pasek_rok.addStretch()

        # --- dwa kafle ---
        self._kafel_poczatkowy = QLabel()
        self._kafel_poczatkowy.setWordWrap(True)
        self._kafel_koncowy = QLabel()
        self._kafel_koncowy.setWordWrap(True)

        ramka_poczatkowy = QGroupBox("Remanent początkowy")
        uklad_poczatkowy = QVBoxLayout(ramka_poczatkowy)
        uklad_poczatkowy.addWidget(self._kafel_poczatkowy)

        ramka_koncowy = QGroupBox("Remanent końcowy")
        uklad_koncowy = QVBoxLayout(ramka_koncowy)
        uklad_koncowy.addWidget(self._kafel_koncowy)

        # Bez tego pierwszy zrzut ekranu
        # pokazywał kafle podpisane „Remanent początkow" i „Remanent
        # końcow" — `QGroupBox` liczy swoją szerokość z ZAWARTOŚCI, a
        # zawartością w stanie 3 jest krótkie „—", nie tytuł. Ucięty
        # tytuł kafla to dokładnie ta rodzina usterek, dla której zrzuty
        # w ogóle powstały (docstring `scripts/zrzuty_gui.py`: ucięte
        # nagłówki kolumn KPIR). Szerokość zmierzona na zrzucie, nie
        # zgadnięta.
        for ramka in (ramka_poczatkowy, ramka_koncowy):
            ramka.setMinimumWidth(220)

        pasek_kafli = QHBoxLayout()
        pasek_kafli.addWidget(ramka_poczatkowy)
        pasek_kafli.addWidget(ramka_koncowy)
        pasek_kafli.addStretch()

        # --- tabela ---
        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        # Wygląd wspólny dla wszystkich tabel programu (wiersz 44 px,
        # wyraźny nagłówek, zaznaczenie całego wiersza) — patrz
        # `gui.powloka.zastosuj_wyglad_tabeli`.
        zastosuj_wyglad_tabeli(self._tabela)
        naglowek_tabeli = self._tabela.horizontalHeader()
        # Re-weryfikacja (`hscroll=1 nadmiar=4` przy realnym oknie
        # 1180x820): `ResizeToContents` liczył szerokość z PEŁNEJ etykiety
        # nagłówka ("Liczba pozycji" — najdłuższa z czterech), nie z
        # treści komórki (data ISO, słowo „początkowy"/„końcowy", krótka
        # liczba) — ten sam wzorzec naprawy co `srodki_trwale.py`
        # (`_SZEROKOSC_KOLUMNY` tamże). Kolumna wąska od `Interactive`
        # ELIDE'uje nagłówek na końcu (`zastosuj_wyglad_tabeli`,
        # bezpieczne), TREŚĆ nigdy nie jest ucinana.
        naglowek_tabeli.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        naglowek_tabeli.resizeSection(0, 95)  # Data (RRRR-MM-DD)
        naglowek_tabeli.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        naglowek_tabeli.resizeSection(1, 90)  # Typ (początkowy / końcowy)
        naglowek_tabeli.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        naglowek_tabeli.resizeSection(2, 120)  # Liczba pozycji
        naglowek_tabeli.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._tabela.itemSelectionChanged.connect(self._wiersz_wybrany)
        # Ekran przewija się w pionie, a tabela bez minimum dostaje wtedy zbyt mało miejsca.
        self._tabela.setMinimumHeight(200)

        #: Stan 3, wariant „ANI JEDEN remanent" (weryfikacja bram):
        #: zero wierszy oznacza brak OBU remanentów naraz (początkowy
        #: musi być pozycją nr 1, więc końcowy bez niego nie istnieje) —
        #: tabela jest wtedy ZASTĘPOWANA ilustrowanym `PustyStan`, nie
        #: tylko opisana obok gołej, zerowierszowej tabeli. Wariant DRUGI
        #: (poczatkowy jest, brakuje tylko końcowego) zostaje na
        #: `_komunikat` POD tabelą — tabela ma wtedy NAPRAWDĘ jeden
        #: wiersz do pokazania, więc zastępowanie jej byłoby ukryciem
        #: prawdziwych danych.
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos = QStackedWidget()
        self._stos.addWidget(self._tabela)
        self._stos.addWidget(self._pusty_stan)

        #: Zdania stanów 1, 3 (wariant drugi) i 5 — leżą POD stosem, bo
        #: `QTableWidget` bez wierszy nie ma gdzie pokazać zdania, a
        #: wiersz-atrapa udawałby dane (wzorzec `kontrola_miesiaca
        #: ._werdykt`).
        self._komunikat = QLabel()
        self._komunikat.setWordWrap(True)

        #: Stan 7-9 widoczny NA EKRANIE, nie tylko w `toolTip`.
        self._etykieta_blokad = QLabel()
        self._etykieta_blokad.setWordWrap(True)

        # --- remanent na koniec miesiąca (art. 44 ust. 2 PIT): ta sama usługa co CLI i strona ---
        self._pole_miesiac = QLineEdit()
        self._pole_miesiac.setPlaceholderText("RRRR-MM")
        self._pole_wartosc_miesieczna = QLineEdit()
        self._pole_wartosc_miesieczna.setObjectName("remanent_wartosc_miesieczna")
        self._pole_wartosc_miesieczna.setPlaceholderText("spis w zł")
        self._pole_wartosc_miesieczna.setToolTip("Wartość spisu z natury na koniec miesiąca w zł.")
        self._przycisk_zapisz_miesieczny = QPushButton("Zapisz remanent miesięczny…")
        self._przycisk_zapisz_miesieczny.setEnabled(False)
        self._przycisk_zapisz_miesieczny.clicked.connect(self._zapisz_miesieczny)
        self._wybor_miesieczny = QComboBox()
        self._przycisk_wycofaj_miesieczny = QPushButton("Wycofaj wybrany remanent miesięczny…")
        self._przycisk_wycofaj_miesieczny.setEnabled(False)
        self._przycisk_wycofaj_miesieczny.clicked.connect(self._wycofaj_miesieczny)

        pasek_miesieczny = QHBoxLayout()
        pasek_miesieczny.addWidget(QLabel("Miesiąc:"))
        pasek_miesieczny.addWidget(self._pole_miesiac)
        pasek_miesieczny.addWidget(QLabel("Wartość (zł):"))
        pasek_miesieczny.addWidget(self._pole_wartosc_miesieczna)
        pasek_miesieczny.addWidget(self._przycisk_zapisz_miesieczny)
        pasek_wycofania_miesiecznego = QHBoxLayout()
        pasek_wycofania_miesiecznego.addWidget(self._wybor_miesieczny)
        pasek_wycofania_miesiecznego.addWidget(self._przycisk_wycofaj_miesieczny)
        ramka_miesieczny = QGroupBox("Remanent na koniec miesiąca")
        uklad_miesieczny = QVBoxLayout(ramka_miesieczny)
        uklad_miesieczny.addLayout(pasek_miesieczny)
        uklad_miesieczny.addLayout(pasek_wycofania_miesiecznego)

        # --- przyciski ---
        self._przycisk_nowy_poczatkowy = QPushButton("+ Nowy remanent — początkowy…")
        self._przycisk_nowy_poczatkowy.setEnabled(False)
        self._przycisk_nowy_poczatkowy.clicked.connect(self._nowy_remanent_poczatkowy)

        self._przycisk_nowy_koncowy = QPushButton("+ Nowy remanent — końcowy…")
        self._przycisk_nowy_koncowy.setEnabled(False)
        self._przycisk_nowy_koncowy.clicked.connect(self._nowy_remanent_koncowy)
        # JEDEN przycisk pierwszorzędny na ekran —
        # remanent końcowy jest tym, co odblokowuje zamknięcie roku
        # (`zamkniecia.py`), więc to on jest głównym „następnym krokiem"
        # tego ekranu, nie początkowy (zwykle przenoszony z poprzedniego
        # roku) ani eksport (czynność wtórna, po fakcie).
        self._przycisk_nowy_koncowy.setProperty("rola", "glowny")

        self._przycisk_eksportuj = QPushButton("Eksportuj")
        self._przycisk_eksportuj.setEnabled(False)
        self._przycisk_eksportuj.clicked.connect(self._eksportuj)

        pasek_przyciskow = QHBoxLayout()
        pasek_przyciskow.addWidget(self._przycisk_nowy_poczatkowy)
        pasek_przyciskow.addWidget(self._przycisk_nowy_koncowy)
        pasek_przyciskow.addStretch()
        pasek_przyciskow.addWidget(self._przycisk_eksportuj)

        # --- panel prawy ---
        self._panel_informacje = QLabel(_ZACHETA_PANELU)
        self._panel_informacje.setWordWrap(True)

        self._tabela_pozycji = QTableWidget(0, len(_KOLUMNY_POZYCJI))
        self._tabela_pozycji.setHorizontalHeaderLabels(_KOLUMNY_POZYCJI)
        zastosuj_wyglad_tabeli(self._tabela_pozycji)
        # Panel szczegółów pokazuje pozycje BEZ akcji wiązanej z
        # zaznaczeniem — `zastosuj_wyglad_tabeli` włącza zaznaczenie
        # wiersza jako wygląd wspólny, tu jest ono wyłączane z powrotem,
        # tak jak było przed ujednoliceniem.
        self._tabela_pozycji.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self._tabela_pozycji.setMinimumHeight(200)
        # panel prawy daje tej tabeli ~290 px
        # (2/5 `podzial`, zawężone marginesem `ramka_panel`) — `Interactive`
        # bez jawnej szerokości (domyślny `zastosuj_wyglad_tabeli`) zostawia
        # kolumnom Qt-owy `defaultSectionSize` (100 px każda), 6×100=600+ px
        # sumy przy 290 px widoku, więc pasek poziomy był WIDOCZNY na
        # zawsze (`probe_kolumny.py`: suma_kolumn=638, viewport=290,
        # nadmiar=348).
        #
        # naprawa mierzyła
        # szerokości na TREŚCI komórek, nie na tekście nagłówka — „Lp."
        # (28 px) i „J.m." (32 px) wyszły węższe niż realny koszt
        # renderowania nagłówka. DWIE przyczyny naraz: (1) `QHeaderView::
        # section` ma w arkuszu `padding: 0 {ODSTEP_M}px` (`styl.qss`,
        # `ODSTEP_M = 12`) — 24 px marginesu w OBIE strony, zanim
        # zostanie choć jeden piksel na tekst; (2) `font-weight: bold`
        # z TEGO SAMEGO selektora NIE trafia do `header.font` /
        # `header.fontMetrics` — QSS na subkontrolce `::section` działa
        # wyłącznie przy MALOWANIU (`QStyleSheetStyle::drawControl`), więc
        # `QFontMetrics` liczone na widgetowej czcionce (regular) zaniża
        # realną (bold) szerokość tekstu o kilka-kilkanaście px na słowo
        # (zmierzone: regular „Wart." to 31 px,
        # bold to 34 px, a autorytatywne `header.sectionSizeHint`, które
        # PRZECHODZI przez ten sam styl co malowanie, daje 67 px).
        # Pierwsza wersja tej poprawki liczyła `fm.horizontalAdvance + 24`
        # na czcionce regular — WYSTARCZAJĄCE w teorii, ale nagłówki i tak
        # ucinały się w praktyce (zrzut, przed tą poprawką
        # pokazywał „L…"/„Tow…"/„J…"/„Ce…"/„Wa…" mimo sumy rzekomo
        # mieszczącej się w 290 px).
        #
        # Poprawka: szerokości NIŻEJ to `header.sectionSizeHint(i)`
        # (Qt-owe, PRZECHODZĄCE przez realny styl/QSS — to samo źródło,
        # z którego korzysta `ResizeToContents`), nie ręczne
        # `QFontMetrics`. DRUGA pułapka (ta sama co szerokość
        # `ksiega.py`): `sectionSizeHint` pod testami (`QT_QPA_PLATFORM=
        # offscreen`, inny fallback fontu niż żywy Windows) jest WIĘKSZE
        # niż na żywej platformie — zmierzone: „Lp." 52 px żywo / 68 px
        # offscreen, „Towar" 71 / 94. Szerokości niżej to offscreen (WIĘKSZE
        # z dwóch, z małym zapasem) — pokrywa obie platformy naraz. Suma
        # sześciu skróconych etykiet („Lp.", „Towar", „Il.", „J.m.", „Cena",
        # „Wart." — `_KOLUMNY_POZYCJI` wyżej) to ~490 px offscreen — DALEKO
        # więcej niż 290 px panelu, mimo skrótów: sam koszt marginesu +
        # obramowania + pogrubienia sześciu kolumn to większość budżetu,
        # zanim doliczy się choć jedną literę tekstu. Dalsze skracanie
        # („Lp"/„Tw"/„Cn") robiłoby nagłówki nieczytelne, więc ZAMIAST
        # elidować (poprzednia naprawa) albo zgadywać niedoszacowaną
        # szerokość (ta naprawa, pierwsza wersja, żywa-platforma-tylko) —
        # kolumna „Towar" traci `Stretch` i dostaje WŁASNY, jawny minimum
        # jak reszta: WSZYSTKIE sześć nagłówków są teraz w pełni czytelne
        # na OBU platformach, kosztem powrotu poziomego paska przewijania
        # (spory nadmiar, offscreen ~200 px) — zgłoszone do „main" jako
        # decyzja zadania: priorytet „nie renderuj pustych" nad
        # priorytetem „zero scrolla" z, bo oba naraz się nie mieszczą
        # w 290 px.
        naglowek_pozycji = self._tabela_pozycji.horizontalHeader()
        naglowek_pozycji.resizeSection(0, 69)  # Lp.
        naglowek_pozycji.resizeSection(1, 95)  # Towar
        naglowek_pozycji.resizeSection(2, 69)  # Il.
        naglowek_pozycji.resizeSection(3, 82)  # J.m.
        naglowek_pozycji.resizeSection(4, 82)  # Cena
        naglowek_pozycji.resizeSection(5, 95)  # Wart.
        naglowek_pozycji.resizeSection(6, 95)  # Zbiór

        # zamiast surowego `<b>...</b>` (nie dostaje
        # koloru ani rozmiaru z arkusza, tylko domyślne pogrubienie Qt) —
        # rola `naglowek-karty`, ten sam wzorzec co podtytuły sekcji w
        # całym programie (`powloka.py`, `pulpit.py`, `historia.py`...).
        etykieta_informacje = QLabel("Informacje")
        etykieta_informacje.setProperty("rola", "naglowek-karty")
        etykieta_pozycje = QLabel("Pozycje remanentu")
        etykieta_pozycje.setProperty("rola", "naglowek-karty")

        ramka_panel = QGroupBox("Remanent — szczegóły")
        uklad_panelu = QVBoxLayout(ramka_panel)
        uklad_panelu.addWidget(etykieta_informacje)
        uklad_panelu.addWidget(self._panel_informacje)
        uklad_panelu.addWidget(etykieta_pozycje)
        uklad_panelu.addWidget(self._tabela_pozycji)

        kolumna_lewa = QVBoxLayout()
        kolumna_lewa.addLayout(pasek_kafli)
        kolumna_lewa.addWidget(self._stos, 1)
        kolumna_lewa.addWidget(self._komunikat)
        kolumna_lewa.addWidget(self._etykieta_blokad)
        kolumna_lewa.addWidget(ramka_miesieczny)
        kolumna_lewa.addLayout(pasek_przyciskow)

        podzial = QHBoxLayout()
        podzial.addLayout(kolumna_lewa, 3)
        podzial.addWidget(ramka_panel, 2)

        # Ekran jest wyższy niż okno (lista, panel pozycji i przyciski pod sobą), więc przewija się w pionie.
        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_rok)
        # Eksport zapisany przez serwer (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_eksportu = PanelPlikowSerwera(watek, self, nazwa_rodzaju="eksport remanentów")
        self._panel_eksportu.setObjectName("remanenty_eksport_serwera")
        uklad.addWidget(self._panel_eksportu)
        uklad.addLayout(podzial)
        self._zakonczenie = SekcjaZakonczenia(self._kontekst, watek, parent=self)
        uklad.addWidget(self._zakonczenie)
        self._przeksztalcenie = SekcjaPrzeksztalcenia(self._kontekst, watek, parent=self, miejsce="remanenty")
        uklad.addWidget(self._przeksztalcenie)

        self._wyczysc_widok()

        # wzorem `bank.py`. Rodzic jest `self` (żyje tak
        # długo, jak ekran) — patrz pułapka opisana przy `NakladkaZajetosci`
        # w `powloka.py`.
        self._zaslona = NakladkaZajetosci(self)
        #: Miesiąc z nagłówka wpisany, gdy ekran był ukryty; czyta się go przy wejściu.
        self._okres_do_odczytu = False

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_LISTA, self._blad)
        router.zarejestruj(_POL_POZYCJE, self._blad)
        router.zarejestruj(_POL_EKSPORT, self._blad)
        router.zarejestruj(_POL_ZAPISZ_POCZATKOWY, self._blad)
        router.zarejestruj(_POL_ZAPISZ_KONCOWY, self._blad)
        router.zarejestruj(_POL_ZAPISZ_MIESIECZNY, self._blad)
        router.zarejestruj(_POL_WYCOFAJ_MIESIECZNY, self._blad)

    # --- pobieranie danych ---

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu: rok ekranu to jego rok, miesiąc wpisuje się w pole remanentu miesięcznego.
        Widoczny ekran czyta od razu, ukryty przy wejściu."""
        self.ustaw_rok(int(okres[:4]))
        self._pole_miesiac.setText(okres)
        if self.isVisible():
            self.odswiez()
        else:
            self._okres_do_odczytu = True

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        super().showEvent(zdarzenie)
        if self._okres_do_odczytu:
            self.odswiez()

    def ustaw_rok(self, rok: int) -> None:
        """Rok z nagłówka (`StanAplikacji.rok_podatkowy`). Pole go tylko pokazuje, więc ekran nie może mieć
        innego roku niż reszta okna (`OknoGlowne._rok_zmieniony` sam mówi, że dwa lata naraz są błędem)."""
        self._pole_rok.setValue(rok)

    def _rok(self) -> int:
        return int(self._pole_rok.value())

    def _pokaz(self) -> None:
        """Stan 1 (ładowanie): zanim odpowiedź wróci, ekran nie może
        pokazywać ani danych sprzed zlecenia, ani zdania stanu pustego —
        oba czytałyby się jako odpowiedź na TO pytanie."""
        self._dane = None
        self._tabela.setRowCount(0)
        # Lista remanentów miesięcznych z poprzedniego odczytu nie może czekać na odpowiedź: wybór
        # wycofania wskazywałby remanent, którego ten rok już nie pokazuje.
        self._wybor_miesieczny.clear()
        self._wyczysc_panel()
        self._kafel_poczatkowy.setText(_tekst_kafla("", 0))
        self._kafel_koncowy.setText(_tekst_kafla("", 0))
        self._etykieta_blokad.setText("")
        self._komunikat.setText("Wczytywanie remanentów…")
        self._stos.setCurrentWidget(self._tabela)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_LISTA, polecenia.pobierz_remanenty_roku, self._rok()
        )
        self._zakonczenie.odswiez()
        self._przeksztalcenie.odswiez()

    def odswiez(self) -> None:
        """Nazwa wspólna z resztą ekranów (`OknoGlowne._odswiez_dane`)."""
        self._okres_do_odczytu = False
        self._pokaz()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — wzorzec z pozostałych ekranów,
        patrz `kontrola_miesiaca.py`/`zamkniecia.py`. Remanent jest
        wielkością podmiotu, więc kafle poprzedniego właściciela pod
        nazwą nowego byłyby po prostu nieprawdą.

        zlecenie w locie (`_ustaw_zajety(True)`) porzucone
        przez zmianę podmiotu NIE dostanie już własnej odpowiedzi z
        `_wynik_gotowy` (kontekst nowego podmiotu ją odrzuci) — bez jawnego
        zdjęcia tu, zasłona zostałaby zawieszona na zawsze (
        innych ekranów, świadomie NIE powielony)."""
        self._zaslona.ukryj()
        self._wyczysc_widok()

    def _wyczysc_widok(self) -> None:
        self._dane = None
        self._wybor_miesieczny.clear()
        self._tabela.setRowCount(0)
        self._wyczysc_panel()
        self._kafel_poczatkowy.setText(_tekst_kafla("", 0))
        self._kafel_koncowy.setText(_tekst_kafla("", 0))
        self._komunikat.setText("")
        self._etykieta_blokad.setText("")
        self._stos.setCurrentWidget(self._tabela)
        self._ustaw_stan_przyciskow()

    def _wyczysc_panel(self) -> None:
        self._panel_informacje.setText(_ZACHETA_PANELU)
        self._tabela_pozycji.setRowCount(0)

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if self._zakonczenie.obsluguje(id_polecenia):
            self._zakonczenie.wynik_gotowy(id_polecenia, wynik)
            return
        if self._przeksztalcenie.obsluguje(id_polecenia):
            self._przeksztalcenie.wynik_gotowy(id_polecenia, wynik)
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._ustaw_zajety(False)
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_POZYCJE:
            self._ustaw_zajety(False)
            self._pokaz_pozycje(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_EKSPORT:
            self._ustaw_zajety(False)
            if wynik is None:
                QMessageBox.information(
                    self,
                    "Nic do eksportu",
                    "Brak remanentów w bazie — nic do wyeksportowania.",
                )
            else:
                self._panel_eksportu.ustaw_pliki([str(wynik)])
                plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
                QMessageBox.information(self, "Eksport zapisany", f"Zapisano plik: {plik}")
        elif id_polecenia == _POL_ZAPISZ_POCZATKOWY:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Remanent zapisany",
                "Remanent początkowy zapisany jako pozycja nr 1 księgi.",
            )
            self._ostrzez_o_niezgodnosci(wynik.ciaglosc)  # type: ignore[attr-defined]
            self._pokaz()
        elif id_polecenia == _POL_ZAPISZ_KONCOWY:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self, "Remanent zapisany", "Remanent końcowy zapisany."
            )
            self._ostrzez_o_niezgodnosci(wynik.ciaglosc)  # type: ignore[attr-defined]
            self._pokaz()
        elif id_polecenia in (_POL_ZAPISZ_MIESIECZNY, _POL_WYCOFAJ_MIESIECZNY):
            self._ustaw_zajety(False)
            self._pole_miesiac.clear()
            self._pole_wartosc_miesieczna.clear()
            self._pokaz()

    def _ostrzez_o_niezgodnosci(self, ciaglosc) -> None:
        """Remanent jest już w księdze, więc ostrzeżenie idzie po zapisie. Gdy początkowy roku nie zgadza się
        z końcowym roku poprzedniego, okno podaje obie kwoty i różnicę tym samym tekstem co wiersz poleceń;
        sama informacja o zapisie tej różnicy nie pokazuje."""
        if ciaglosc.stan != "niezgodne":
            return
        QMessageBox.warning(
            self,
            "Remanenty nie zgadzają się",
            f"UWAGA: {polecenia.tekst_niezgodnosci_ciaglosci(ciaglosc)}\n\n"
            "Remanent jest już zapisany i program go nie zmienia. Sprawdź spisy przed zamknięciem roku.",
        )

    def _pokaz_dane(self, dane: polecenia.RemanentyRoku) -> None:
        self._dane = dane
        self._wyczysc_panel()
        self._wybor_miesieczny.clear()
        for miesiac, wartosc in dane.miesieczne:
            self._wybor_miesieczny.addItem(f"{miesiac}: {wartosc} zł", userData=miesiac)

        self._tabela.blockSignals(True)
        self._tabela.setRowCount(len(dane.wiersze))
        for nr, wiersz in enumerate(dane.wiersze):
            self._tabela.setItem(nr, 0, QTableWidgetItem(wiersz.data))
            self._tabela.setItem(nr, 1, QTableWidgetItem(wiersz.typ_tekst))
            self._tabela.setItem(nr, 2, QTableWidgetItem(str(wiersz.liczba_pozycji)))
            self._tabela.setItem(nr, 3, QTableWidgetItem(f"{wiersz.wartosc_tekst} zł"))
        self._tabela.clearSelection()
        self._tabela.blockSignals(False)

        liczby = {w.typ: w.liczba_pozycji for w in dane.wiersze}
        self._kafel_poczatkowy.setText(
            _tekst_kafla(dane.kafel_poczatkowy_tekst, liczby.get("poczatkowy", 0))
        )
        self._kafel_koncowy.setText(
            _tekst_kafla(dane.kafel_koncowy_tekst, liczby.get("koncowy", 0))
        )

        if dane.wiersze:
            self._komunikat.setText(_zdanie_stanu_pustego(dane))
            self._stos.setCurrentWidget(self._tabela)
        else:
            # Stan 3, wariant „ani jeden remanent" — patrz komentarz przy
            # `self._pusty_stan` w `__init__`.
            self._komunikat.setText("")
            self._pusty_stan.ustaw(
                STAN_INFORMACJA, "pusty-dokumenty", naglowek=_zdanie_stanu_pustego(dane)
            )
            self._stos.setCurrentWidget(self._pusty_stan)
        self._ustaw_stan_przyciskow()

    def _pokaz_pozycje(self, pozycje: list[polecenia.PozycjaRemanentuWidok]) -> None:
        self._tabela_pozycji.setRowCount(len(pozycje))
        for nr, pozycja in enumerate(pozycje):
            self._tabela_pozycji.setItem(nr, 0, QTableWidgetItem(str(pozycja.lp)))
            self._tabela_pozycji.setItem(nr, 1, QTableWidgetItem(pozycja.nazwa))
            self._tabela_pozycji.setItem(nr, 2, QTableWidgetItem(pozycja.ilosc))
            self._tabela_pozycji.setItem(nr, 3, QTableWidgetItem(pozycja.jm))
            self._tabela_pozycji.setItem(
                nr, 4, QTableWidgetItem(f"{pozycja.cena_jednostkowa_tekst} zł")
            )
            self._tabela_pozycji.setItem(
                nr, 5, QTableWidgetItem(f"{pozycja.wartosc_tekst} zł")
            )
            self._tabela_pozycji.setItem(nr, 6, QTableWidgetItem(pozycja.zbior_tekst))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Zapadka `przyjmij` również w `_blad` — błąd zaległego
        # zlecenia z podmiotu, który właściciel już opuścił, nie ma prawa
        # przepisać widoku podmiotu widocznego teraz.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_LISTA:
            # Stan 5: kafle i wiersze z POPRZEDNIEGO,
            # udanego pokazu nie mogą zostać na ekranie — właściciel
            # patrzący na „45 000,00 zł" nie ma jak poznać, że to wynik
            # sprzed błędu, a nie odpowiedź na jego bieżące żądanie. Same
            # puste kafle bez zdania wyglądałyby z kolei jak stan 3
            # („brak remanentu"), czyli twierdzenie o świecie, którego
            # program w tej chwili NIE ZNA (wzorzec `kontrola_miesiaca`).
            self._dane = None
            self._tabela.setRowCount(0)
            self._wyczysc_panel()
            self._kafel_poczatkowy.setText(_tekst_kafla("", 0))
            self._kafel_koncowy.setText(_tekst_kafla("", 0))
            self._etykieta_blokad.setText("")
            self._wybor_miesieczny.clear()
            self._komunikat.setText("Nie udało się wczytać remanentów.")
            # Bitmapa jest zarezerwowana dla czterech sytuacji
            # (`gui/zasoby.py`) — błąd odczytu lokalnej bazy nie
            # jest żadną z nich, więc stan 5 zostaje na tabeli (pustej),
            # nie na `PustyStan` (ten sam wybór co `screens/ksiega.py`).
            self._stos.setCurrentWidget(self._tabela)
            self._ustaw_stan_przyciskow()
        elif id_polecenia == _POL_POZYCJE:
            # Panel prawy z pozycjami sprzed błędu opisywałby remanent,
            # którego pozycji program w tej chwili nie odczytał.
            self._wyczysc_panel()
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        """Stany 7-9: przycisk gaśnie WYŁĄCZNIE z podanym powodem —
        `setToolTip` plus zdanie w `_etykieta_blokad`. Kolejność: własna
        blokada operacji (`blokada_*`: rok zamknięty, remanent już
        istnieje, wpisy przed pozycją nr 1) przed `brak_eksportu` —
        pierwsza mówi o księdze, druga o konfiguracji, a księga jest
        powodem, który zostaje nawet po naprawieniu konfiguracji."""
        dane = self._dane
        gotowe = not zajety and dane is not None

        powod_poczatkowy = ""
        powod_koncowy = ""
        powod_eksportu = ""
        if dane is not None:
            powod_poczatkowy = dane.blokada_poczatkowy or dane.brak_eksportu
            powod_koncowy = dane.blokada_koncowy or dane.brak_eksportu
            powod_eksportu = (
                _BRAK_EKSPORTU_DLA_PRZYCISKU if dane.brak_eksportu else ""
            )

        self._przycisk_nowy_poczatkowy.setEnabled(gotowe and not powod_poczatkowy)
        self._przycisk_nowy_poczatkowy.setToolTip(powod_poczatkowy)
        self._przycisk_nowy_koncowy.setEnabled(gotowe and not powod_koncowy)
        self._przycisk_nowy_koncowy.setToolTip(powod_koncowy)
        self._przycisk_eksportuj.setEnabled(gotowe and not powod_eksportu)
        self._przycisk_eksportuj.setToolTip(powod_eksportu)
        # Remanent miesięczny: rok zamknięty blokuje oba przyciski, bo domena odmawia zapisu i wycofania.
        miesieczny_wolny = gotowe and dane is not None and not dane.rok_zamkniety
        self._przycisk_zapisz_miesieczny.setEnabled(bool(miesieczny_wolny))
        self._przycisk_wycofaj_miesieczny.setEnabled(bool(miesieczny_wolny) and self._wybor_miesieczny.count() > 0)

        self._przycisk_pokaz.setEnabled(not zajety)

        if dane is not None:
            # Kolejność zachowana, duplikaty usunięte: rok zamknięty daje
            # OBA `blokada_*` tym samym zdaniem (stan 8) i pokazanie go
            # dwa razy pod rząd czytałoby się jak dwie różne przeszkody.
            widoczne: list[str] = []
            for powod in (powod_poczatkowy, powod_koncowy, powod_eksportu):
                if powod and powod not in widoczne:
                    widoczne.append(powod)
            self._etykieta_blokad.setText("<br>".join(widoczne))

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()

    # --- panel prawy ---

    def _zaznaczony_wiersz(self) -> polecenia.WierszRemanentuWidok | None:
        dane = self._dane
        if dane is None:
            return None
        nr = self._tabela.currentRow()
        if nr < 0 or nr >= len(dane.wiersze):
            return None
        return dane.wiersze[nr]

    def _wiersz_wybrany(self) -> None:
        wiersz = self._zaznaczony_wiersz()
        if wiersz is None:
            self._wyczysc_panel()
            return
        self._panel_informacje.setText(_opis_remanentu(wiersz))
        self._tabela_pozycji.setRowCount(0)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POZYCJE,
            polecenia.pobierz_pozycje_remanentu,
            wiersz.id,
        )

    # --- akcje ---

    def _eksportuj(self) -> None:
        dane = self._dane
        if dane is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_EKSPORT,
            polecenia.eksportuj_remanenty,
            opis="Eksport remanentów (wszystkie lata).",
        )

    def _nowy_remanent_poczatkowy(self) -> None:
        """Przebieg powtórzony co do kroku za `EkranZamkniecia._wpisz_
        remanent_poczatkowy` — formularz, potem DRUGA brama nazywająca
        zapisywaną treść, dopiero potem zlecenie."""
        dane = self._dane
        if dane is None:
            return
        dialog = ekran_zamkniecia._RemanentPoczatkowyDialog(dane.rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        pozycje = dialog.pozycje()
        wartosc = dialog.wartosc()
        potwierdzenie = ekran_zamkniecia._PotwierdzRemanentDialog(
            f"Zapisz remanent początkowy {dane.rok}",
            pozycje,
            wartosc,
            parent=self,
            data_spisu=dialog.data_spisu(),
        )
        if potwierdzenie.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_POCZATKOWY,
            polecenia.zapisz_remanent_poczatkowy,
            dane.rok,
            dialog.data_spisu(),
            wartosc,
            pozycje=pozycje,
            opis=f"Remanent początkowy roku {dane.rok}.",
        )

    def _nowy_remanent_koncowy(self) -> None:
        """Jak wyżej. Data nie jest polem dialogu — `kpir.zamkniecie_roku.
        zapisz_remanent_koncowy` odmawia wszystkiego poza 31.12 roku."""
        dane = self._dane
        if dane is None:
            return
        dialog = ekran_zamkniecia._RemanentKoncowyDialog(dane.rok, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        pozycje = dialog.pozycje()
        wartosc = dialog.wartosc()
        potwierdzenie = ekran_zamkniecia._PotwierdzRemanentDialog(
            f"Zapisz remanent końcowy {dane.rok}", pozycje, wartosc, parent=self
        )
        if potwierdzenie.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_KONCOWY,
            polecenia.zapisz_remanent_koncowy,
            dane.rok,
            date(dane.rok, 12, 31),
            wartosc,
            pozycje=pozycje,
            opis=f"Remanent końcowy roku {dane.rok}.",
        )

    def _zapisz_miesieczny(self) -> None:
        dane = self._dane
        if dane is None:
            return
        miesiac = self._pole_miesiac.text().strip()
        wartosc = self._pole_wartosc_miesieczna.text().strip()
        if not miesiac or not wartosc:
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc (RRRR-MM) i wartość spisu w zł.")
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zapis remanentu miesięcznego",
            f"Zapisać remanent na koniec {miesiac} na {wartosc} zł? Różnica z remanentem początkowym roku "
            "wejdzie do dochodu narastającego tylko za ten miesiąc; bez spisu na koniec miesiąca wynosi zero.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAPISZ_MIESIECZNY,
            polecenia.zapisz_remanent_miesieczny,
            miesiac,
            wartosc,
            opis=f"Remanent na koniec {miesiac}.",
        )

    def _wycofaj_miesieczny(self) -> None:
        numer = self._wybor_miesieczny.currentData()
        if numer is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Wycofanie remanentu miesięcznego",
            f"Wycofać remanent na koniec {numer}? Stan znika z łańcucha różnic roku, ślad zostaje w dzienniku.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYCOFAJ_MIESIECZNY,
            potwierdzone_w_dialogu(self._watek, polecenia.wycofaj_remanent_miesieczny),
            numer,
            opis=f"Wycofanie remanentu na koniec {numer}.",
        )


def _tekst_kafla(wartosc_tekst: str, liczba_pozycji: int) -> str:
    """Stan 3: kafel bez remanentu pokazuje `—`, NIGDY
    `0,00 zł`. To nie jest kosmetyka — spis o wartości zero jest
    dopuszczalny i częsty (usługodawca bez towaru na stanie, patrz
    `kpir.model.zapisz_pozycje_remanentu`), więc `0,00 zł` w kaflu to
    twierdzenie „spis zrobiono i nic nie zawierał". Brak spisu jest
    twierdzeniem przeciwnym: rok nie da się zamknąć."""
    if not wartosc_tekst:
        return f"<b>{_BRAK}</b><br>Liczba pozycji: {_BRAK}"
    return f"<b>{wartosc_tekst} zł</b><br>Liczba pozycji: {liczba_pozycji}"


def _zdanie_stanu_pustego(dane: polecenia.RemanentyRoku) -> str:
    """Stan 3, oba warianty. Pierwsze zdanie
    odpowiada odmowie `kpir.rok_niekompletny` z `kpir.zamkniecie_roku.waliduj_
    kompletnosc_roku`, więc ekran mówi to samo, co powiedziałaby domena
    przy próbie zamknięcia roku."""
    if not dane.kafel_poczatkowy_tekst:
        return (
            f"Brak remanentu początkowego dla roku {dane.rok} — bez niego "
            "nie da się zamknąć roku."
        )
    if not dane.kafel_koncowy_tekst:
        return "Brak remanentu końcowego (spis na 31.12)."
    return ""


def _opis_remanentu(wiersz: polecenia.WierszRemanentuWidok) -> str:
    """Sekcja „Informacje" panelu prawego. Bez `Status` i bez `Wpływ na
    dochód` — patrz docstring modułu. `Zmodyfikowany` też nie ma:
    schemat trzyma wyłącznie `utworzono_ts`, a remanent nie ma ścieżki
    edycji."""
    sciezka = wiersz.sciezka_dokumentu or _BRAK
    return (
        f"Data: {wiersz.data}<br>"
        f"Typ: {wiersz.typ_tekst}<br>"
        f"Liczba pozycji: {wiersz.liczba_pozycji}<br>"
        f"Wartość: {wiersz.wartosc_tekst} zł<br>"
        f"Ścieżka dokumentu: {sciezka}<br>"
        f"Utworzony: {wiersz.utworzono_ts}"
    )
