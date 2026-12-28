"""Ekran „Skrzynka pracy".

Widok WYŁĄCZNIE odczytowy nad `uslugi.skrzynka.skrzynka_pracy`. Nie ma
tu ani jednej operacji mutującej i nie będzie — pozycja skrzynki znika
wtedy i tylko wtedy, gdy przestaje istnieć STAN, który ją powołał
(docstring warstwy usług, sekcja „Czysta funkcja stanu bazy"). Nie ma
więc czego „odhaczać": przycisk „Zrobione" nad wyliczaną listą byłby
obietnicą, że da się zdjąć wiersz, nie ruszając księgi.

## Czego tu nie ma — i dlaczego

1. **Zakładka `Nowe` i kropka „nieprzeczytane".** Warstwa usług nie ma
   takiego stanu i to jest jej rozstrzygnięcie, nie brak: „widziałem to
   zadanie" wymagałoby TABELI, a tabeli nikt nie zamówił. `KATEGORIE`
   ma cztery pozycje, `Skrzynka.liczniki` pięć par razem z `Wszystkie` —
   ten ekran układa zakładki WPROST z `liczniki` i nie dokłada piątej.
   Gdyby `Nowe` kiedyś powstało, pojawi się tu samo, bez zmiany w tym
   pliku; dopisanie go dziś byłoby zakładką, która nigdy niczego nie
   zawęża.
2. **Panel „Propozycja klasyfikacji (AI)" z pewnością w procentach,
   kontem księgowym i listą dowodów.** Program nie ma klasyfikatora i
   nie ma pola, w którym taka propozycja mogłaby przyjechać —
   `PozycjaSkrzynki` ma tytuł, zdanie, wagę, termin, źródło, cel
   nawigacji i naprawę. Panel szczegółów pokazuje dokładnie te pola.
3. **Przyciski „Zatwierdź i zaksięguj" / „Popraw propozycję" /
   „Odrzuć".** Wszystkie trzy są mutacjami dokumentu, a ten ekran nie
   mutuje niczego. Zamiast nich stoi jeden przycisk, który prowadzi do
   EKRANU naprawy (`PozycjaSkrzynki.cel_nawigacji`) — tam mutacja ma
   swoje miejsce, swoje bramki i swój dziennik.
4. **Panel „Źródłowy dokument" z numerem faktury, kwotami netto/VAT/
   brutto i adresem dostawcy.** `PozycjaSkrzynki` niesie o dokumencie
   dokładnie tyle, ile zmieściło się w `tytul` i `zdanie`. Trzy puste
   rubryki „Netto/VAT/Brutto" udawałyby, że ekran zna kwoty tej faktury.
5. **Osobny rząd kafli licznikowych NAD zakładkami.** Pokazywałby
   te same pięć nazw i te same pięć liczb DWA RAZY:
   raz jako zakładki, raz jako kafle. Liczby są tu wpisane w zakładki,
   bo dwie kontrolki na jeden wybór to dwa miejsca, w których licznik
   może się rozjechać z listą pod nim.

## Trzy różne zera

Pusta tabela na tym ekranie może znaczyć trzy różne rzeczy i każda ma
tu własne zdanie:

* **stan 3** — policzono siedem źródeł, żadne nic nie zgłasza. To jest
  twierdzenie i wolno je postawić WYŁĄCZNIE przy pustym `bledy_zrodel`.
* **stan degradacji** — lista jest pusta albo krótsza, bo któreś źródło
  padło (`Skrzynka.bledy_zrodel`, ten sam wzorzec co `StanSystemu
  .automat_blad`). Pas nad tabelą wymienia źródła Z POWODEM; bez niego
  pusta skrzynka po awarii wygląda jak spokojny dzień.
* **stan 5** — nie udało się w ogóle odczytać. „NIE WIADOMO", nie „nic
  nie czeka".

Czwarte zero jest węższe i też ma swoje zdanie: wybrana ZAKŁADKA jest
pusta, choć skrzynka pusta nie jest."""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.bledy import OknoError
from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_decyzje_organu import DialogDecyzjeOrganu
from eliczydlo.gui.dialogi_rachunek_vat import DialogRachunekVat
from eliczydlo.gui.pole_daty import PoleDatyBezWartosciPoczatkowej
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    STAN_OCZEKUJE,
    STAN_WYMAGA_UWAGI,
    STAN_ZABLOKOWANE,
    Karta,
    NakladkaZajetosci,
    PigulkaStanu,
    PustyStan,
    naglowek_ekranu,
    separator,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.zakonczenie_dzialalnosci import SekcjaPrzeksztalcenia
from eliczydlo.uslugi import kalendarz as uslugi_kalendarz
from eliczydlo.uslugi import likwidacja as uslugi_likwidacja
from eliczydlo.uslugi import monitoring as uslugi_monitoring
from eliczydlo.uslugi import zdarzenia_podmiotu as uslugi_zdarzenia
from eliczydlo.uslugi.ksiegi_dokumenty import prowadzi_ksiegi_handlowe
from eliczydlo.uslugi.skrzynka import IDENTYFIKATOR_PKD, KATEGORIE, PozycjaSkrzynki, Skrzynka, liczba_pozycji_czeka
from eliczydlo.uslugi.zawieszenie import WARUNEK_ART_22, Zawieszenie

_POL_SKRZYNKA = "skrzynka_pracy"
_POL_KALENDARZ = "skrzynka_kalendarz"
_POL_POTWIERDZ = "skrzynka_potwierdz_monitoring"


_POL_PKD = "skrzynka_potwierdz_pkd"
_POL_ZDARZENIE = "skrzynka_zdarzenie_podmiotu"
_POL_ZDARZENIA_WPISANE = "skrzynka_zdarzenia_wpisane"
_POL_WYCOFANIE = "skrzynka_zdarzenie_wycofanie"
_POL_LIKWIDACJA = "skrzynka_otworz_likwidacje"
_POL_ZAWIESZENIE = "skrzynka_zawieszenie"
_POL_ZAWIESZENIA = "skrzynka_zawieszenia"
_POL_USUN_ZAWIESZENIE = "skrzynka_usun_zawieszenie"
_POL_WZNOW_ZAWIESZENIE = "skrzynka_wznow_zawieszenie"
_KOLUMNY_ZAWIESZEN = ("Nr", "Od", "Do", "Podstawa")
_BRAK_ZAWIESZEN = "Brak wpisanych zawieszeń działalności."
_POL_OGLOSZENIE = "skrzynka_ogloszenie_likwidacji"



#: Etykieta zakładki „bez zawężania". Ta sama, którą `Skrzynka.liczniki`
#: stawia jako parę pierwszą — trzymana tu jako stała, bo ekran filtruje
#: po niej i porównanie z literałem w trzech miejscach rozjechałoby się
#: przy pierwszej zmianie napisu.
WSZYSTKIE = "Wszystkie"

_KOLUMNY = ("Termin", "Zadanie", "Źródło", "Kategoria", "Waga")

#: Szerokości stałe dla WSZYSTKICH pięciu kolumn, „Zadanie" WŁĄCZNIE.
#: Kolumny 0/2/3/4 są CIASNE — dobrane pod NAJDŁUŻSZĄ realną wartość
#: (patrz `uslugi.skrzynka`), bez zapasu chromu nagłówka, który dawał
#: stary `ResizeToContents`. „Zadanie" dostaje jawną, hojną szerokość
#: zamiast `Stretch` — patrz uzasadnienie niżej.
#:
#: ## Dwie ślepe uliczki
#:
#: 1. **`Stretch` na „Zadanie" + `ResizeToContents` na Terminie/Źródle**:
#:    zmierzone na GOŁYM widżecie (pełne 1180 px)
#:    wychodzi dobrze, ale w REALNYM oknie tabela ma szerokość treści
#:    ekranu bez nawigacji bocznej (`styl.SZEROKOSC_NAWIGACJI`) — realna
#:    szerokość jest o kilkaset pikseli węższa. Tam `ResizeToContents` rozpycha Źródło
#:    do ~137 px pod nagłówek + dopełnienie sortowania, zostawiając dla
#:    „Zadanie" (Stretch, bierze WYŁĄCZNIE resztę) ~75 px: „Skład…”.
#: 2. **`Stretch` + `QHeaderView.setMinimumSectionSize`**:
#:    `setMinimumSectionSize` jest WSPÓLNY dla CAŁEGO
#:    nagłówka — podbija też CIASNE stałe szerokości kolumn 0/2/3/4
#:    w górę do tej samej wartości, `_tabela` żąda nierealnie
#:    szerokiego minimum, które przez `_lewa` psuje poziomy podział 3:2
#:    na listę i szczegóły (zmierzone: `_lewa`/`_prawa` PO RÓWNO, 640/640,
#:    zamiast 3:2) — i mimo to „Zadanie" dostaje tylko 100 px,
#:    bo po wyczerpaniu miejsca przez podbite kolumny stałe Qt przydziela
#:    Stretch to, co zostało, ignorując WŁASNY globalny próg.
#:
#: Jawna szerokość na WSZYSTKICH kolumnach (żadnej `Stretch`, żadnego
#: `setMinimumSectionSize`) omija oba mechanizmy: każda kolumna dostaje
#: DOKŁADNIE tyle, ile ma dostać, niezależnie od tego, ile miejsca ma
#: tabela. Gdy suma przerasta realną szerokość widoku, `QTableWidget`
#: dostaje poziomy suwak (domyślne zachowanie) — to jest kompromis
#: ŚWIADOMY: lepszy suwak niż ucięte zdanie zadania, jedyna kolumna,
#: którą użytkownik MUSI przeczytać w całości, żeby wiedzieć, co robić.
#:
#: ## Kalibracja na realnym foncie
#:
#: Rok w terminie jest daną ROZSTRZYGAJĄCĄ (30.04.2026 i 30.04.2027 to
#: dwa różne obowiązki), więc „21.03.2026” nie może się ucinać do
#: „21.03.20…". Testy GUI mierzą na realnym kroju:
#: `tests.conftest.KROJ_TESTOW_GUI`/`STOPIEN_TESTOW_GUI` z
#: `QT_QPA_FONTDIR` (jawne `app.setFont(QFont("Segoe UI", 9))`, bo
#: sama zmienna środowiskowa nie wystarcza — offscreen QPA i tak
#: sięga po krój zastępczy bez wymuszonego `setFont`). Progi niżej są
#: zmierzone `QFontMetrics.horizontalAdvance` NA REALNYM foncie
#: i arkuszu (`styl.arkusz` naniesiony PRZED pomiarem, jak w
#: produkcji) plus padding komórki `2×styl.ODSTEP_M`
#: (`QTableView::item` w `styl.qss`) — krojem „Segoe UI” 9pt, po
#: kaskadzie stylu (`styl.KROJ`/`styl.ROZMIAR_BAZOWY`, 14 px):
#:
#: - Termin: „21.03.2026” i „30.04.2027” w całości, z rokiem; pilnuje
#:   tego asercja w `tests/test_gui_skrzynka.py`.
#: - Waga: „Średnia” (najszersza z trzech napisów wagi, `PozycjaSkrzynki.waga_napis`);
#:   pilnuje `tests/test_gui_szerokosci_tekstu.py`.
#: - Kategoria: „Do zatwierdzenia” ma 121 px treści, +24 px padding = 145 px
#:   potrzebne; pilnuje tego asercja w `tests/test_gui_skrzynka.py`.
#: - Źródło: „Rozliczenie miesiąca” (najdłuższa wartość, `uslugi.skrzynka`)
#:   ma 144 px treści, +24 px = 168 px potrzebne; pilnuje
#:   `tests/test_gui_szerokosci_tekstu.py`.
#:
#: Zapas na inny krój zastępczy (maszyna bez Segoe UI: fixture w `conftest.py`
#: nie wywraca bramki, tylko zostawia krój systemu, który może być szerszy)
#: jest w każdej wartości poniżej.
#:
#: Poziomy suwak (patrz akapit o priorytecie wyżej) jest zaakceptowanym
#: kompromisem właśnie po to, żeby dało się dać każdej kolumnie zapas,
#: nie tylko Zadaniu.
_SZEROKOSC_KOLUMNY: dict[int, int] = {
    0: 110,  # Termin — „21.03.2026”/„30.04.2027” w całości, z zapasem
    1: 280,  # Zadanie — priorytet szerokości
    2: 176,  # Źródło — „Rozliczenie miesiąca” (najdłuższa wartość) w całości
    3: 150,  # Kategoria — „Do zatwierdzenia” w całości (145 px potrzebne)
    4: 85,  # Waga — „Średnia” (najdłuższa) w całości
}

#: Kategoria -> stan pigułki (`powloka.STANY_KROKU`).
#:
#: `Do zatwierdzenia` dostaje `oczekuje`, a NIE `zakonczono`, choć
#: pozycja „przeszła wszystkie sprawdzenia": pigułka `zakonczono` w tym programie
#: znaczy „zrobione" i czytałaby się jako „miesiąc zamknięty" nad
#: wierszem, który mówi coś dokładnie odwrotnego — że zamknięcia wciąż
#: brakuje. `Terminy` z tego samego powodu: termin, który jeszcze nie
#: minął, na nic nie czeka poza upływem czasu.
_STAN_KATEGORII: dict[str, str] = {
    "Zablokowane": STAN_ZABLOKOWANE,
    "Do decyzji": STAN_WYMAGA_UWAGI,
    "Do zatwierdzenia": STAN_OCZEKUJE,
    "Terminy": STAN_OCZEKUJE,
}

_TEKST_LADOWANIA = "Ładowanie…"

#: Stan 5 (błąd odczytu). Osobna stała, bo test porównuje z nią wprost —
#: zdanie o „NIE WIADOMO" ma być JEDNO, a nie trzy podobne.
POWOD_BLAD_ODCZYTU = (
    "NIE WIADOMO — nie udało się policzyć skrzynki. To NIE znaczy „nic nie "
    "czeka”: znaczy, że program w tej chwili nie wie. Napraw przyczynę błędu "
    "i naciśnij „Pokaż” ponownie."
)


class _DialogKalendarza(QDialog):
    """Zakres dat eksportu kalendarza (.ics). Domyślnie BIEŻĄCY rok: terminy
    rozrzucone są po całym roku (JPK co miesiąc, zeznanie roczne wiosną, spis z
    natury w grudniu), więc miesiąc byłby eksportem na pół gwizdka. Zakres
    sprawdza dopiero funkcja usługowa (`uslugi.kalendarz.zapisz_kalendarz`):
    „od" po „do" to odmowa z komunikatem, nie cisza."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Zapisz kalendarz terminów (.ics)")

        rok = date.today().year
        self._od = QDateEdit(QDate(rok, 1, 1))
        self._od.setCalendarPopup(True)
        self._od.setDisplayFormat("yyyy-MM-dd")
        self._do = QDateEdit(QDate(rok, 12, 31))
        self._do.setCalendarPopup(True)
        self._do.setDisplayFormat("yyyy-MM-dd")

        formularz = QFormLayout()
        formularz.addRow("Od:", self._od)
        formularz.addRow("Do:", self._do)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(przyciski)

    def od_tekst(self) -> str:
        return self._od.date().toString("yyyy-MM-dd")

    def do_tekst(self) -> str:
        return self._do.date().toString("yyyy-MM-dd")


class EkranSkrzynka(QWidget):
    """Kolejka WYJĄTKÓW wymagających."""

    #: (`PozycjaSkrzynki.cel_nawigacji`) — użytkownik chce iść do ekranu
    #: naprawy tej pozycji. Ładunkiem jest ETYKIETA celu z warstwy usług
    #: („Wysyłki", „Zamknięcia"), nie klucz ekranu: ten ekran nie wie i
    #: nie ma prawa wiedzieć, jak `okno_glowne` nazywa swoje strony.
    #: Tłumaczenie etykiety na klucz jest w `okno_glowne._CELE_SKRZYNKI`
    #: i pilnuje go asercja przy budowie okna.
    zadano_ekran = Signal(str)

    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._dialog_decyzji: DialogDecyzjeOrganu | None = None
        self._dialog_rachunku: DialogRachunekVat | None = None
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._skrzynka: Skrzynka | None = None
        # Etykiety celów, które okno umie otworzyć dla tego podmiotu (`okno_glowne.cele_skrzynki`).
        self._cele_otwieralne: frozenset[str] = frozenset()
        self._zawieszenia: tuple[Zawieszenie, ...] = ()
        #: Pozycje POKAZANE w tabeli, w kolejności wierszy — po zawężeniu
        #: zakładką. Wiersz tabeli nie może szukać swojej pozycji po
        #: numerze w `Skrzynka.pozycje`, bo to są dwie różne numeracje,
        #: gdy zakładka zawęża.
        self._widoczne: tuple[PozycjaSkrzynki, ...] = ()
        #: Pozycja pokazana w panelu szczegółów. Trzymana OSOBNO od
        #: zaznaczenia tabeli, bo panel bywa pusty przy niepustej tabeli
        #: (chwila po przefiltrowaniu) i przycisk „Przejdź" pyta o TO
        #: pole, nie o `currentRow`.
        self._zaznaczona: PozycjaSkrzynki | None = None
        self._zajety = False

        # `naglowek_ekranu` (rola `tytul-ekranu`) zamiast
        # gołego `QLabel` + `<h2>` — stopień/grubość/kolor mają brać się
        # ze `styl.qss`, nie z domyślnej skali HTML Qt.
        self._naglowek = naglowek_ekranu("Skrzynka pracy")

        self._pole_okres = QLineEdit()
        # Placeholder w tym polu jest ucinany przy szerokości z paska (ok. 165 px), więc
        # zostaje sam format, a reguła pustego pola idzie do podpowiedzi.
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._pole_okres.setToolTip("Puste pole oznacza miesiąc bieżący.")
        self._pole_okres.setMaximumWidth(240)
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self.odswiez)
        self._przycisk_decyzje = QPushButton("Decyzje organu…")
        self._przycisk_decyzje.setObjectName("skrzynka_decyzje_organu")
        self._przycisk_decyzje.setToolTip(
            "Decyzje organu o ratach i odroczeniu: dodanie, wpłata raty, usunięcie. Ta sama funkcja "
            "co `podatki decyzja` w CLI."
        )
        self._przycisk_decyzje.clicked.connect(self._otworz_decyzje)
        self._przycisk_rachunek = QPushButton("Rachunek VAT…")
        self._przycisk_rachunek.setObjectName("skrzynka_rachunek_vat")
        self._przycisk_rachunek.setToolTip(
            "Wnioski o przekazanie środków z rachunku VAT (art. 108b) i zapłaty z rachunku VAT przed terminem "
            "(art. 108d). Ta sama funkcja co `podatki rachunek-vat` w CLI."
        )
        self._przycisk_rachunek.clicked.connect(self._otworz_rachunek_vat)
        self._przycisk_kalendarz = QPushButton("Zapisz kalendarz (.ics)")
        self._przycisk_kalendarz.setToolTip(
            "Plik iCalendar z terminami podmiotu za wybrany okres, do "
            "zaimportowania w kalendarzu. Ten sam plik co polecenie "
            "`rozliczenie kalendarz`; program niczego nie wysyła."
        )
        self._przycisk_kalendarz.clicked.connect(self._zapisz_kalendarz)

        self._zakladki = QTabBar()
        self._zakladki.setExpanding(False)
        self._zakladki.setDrawBase(False)
        for nazwa in (WSZYSTKIE, *KATEGORIE):
            self._zakladki.addTab(nazwa)
        self._zakladki.currentChanged.connect(self._zakladka_zmieniona)

        # Pas degradacji — patrz docstring modułu, „stan degradacji".
        # Ukryty, dopóki `bledy_zrodel` jest puste; NIGDY nie zastępuje
        # tabeli, bo pozostałe źródła policzyły się normalnie i ich
        # pozycje są prawdziwe.
        self._pas_zrodel = QLabel()
        self._pas_zrodel.setObjectName("skrzynka_bledy_zrodel")
        self._pas_zrodel.setWordWrap(True)
        self._pas_zrodel.setVisible(False)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        # Wygląd wspólny dla KAŻDEJ tabeli programu (wysokość wiersza z
        # tokenów, brak edycji w miejscu, zaznaczenie całych wierszy) —
        # patrz `powloka.zastosuj_wyglad_tabeli`. Wołane PRZED pętlą
        # niżej, bo ustawia domyślny tryb zmiany szerokości kolumn dla
        # CAŁEGO nagłówka; pętla niżej nadpisuje go dla wszystkich pięciu
        # kolumn jawnymi, stałymi szerokościami (patrz
        # `_SZEROKOSC_KOLUMNY`).
        zastosuj_wyglad_tabeli(self._tabela)
        # Ekran przewija się w pionie, więc tabela nie może się ścisnąć do paska; kilka wierszy zostaje widoczne.
        self._tabela.setMinimumHeight(200)
        naglowek_tabeli = self._tabela.horizontalHeader()
        # WSZYSTKIE pięć kolumn dostają szerokość STAŁĄ —
        # ani `ResizeToContents`, ani `Stretch` — patrz uzasadnienie i
        # historia dwóch nieudanych prób przy `_SZEROKOSC_KOLUMNY`.
        for numer, szerokosc in _SZEROKOSC_KOLUMNY.items():
            naglowek_tabeli.setSectionResizeMode(
                numer, QHeaderView.ResizeMode.Interactive
            )
            naglowek_tabeli.resizeSection(numer, szerokosc)
        # domyślny `ScrollPerItem` liczy
        # zasięg poziomego paska w CAŁYCH kolumnach, nie w pikselach — przy
        # 5 kolumnach i wąskim viewpoincie dawało to `maximum` rzędu
        # 1-2, co jest podejrzane (72 px
        # realnego nadmiaru zgubione w zaokrągleniu do kroku kolumny).
        # `ScrollPerPixel` liczy zasięg WPROST z nadmiaru w pikselach —
        # płynny, przewidywalny, i to on właściwie odzwierciedla to, co
        # naprawdę wystaje poza kadr.
        self._tabela.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self._tabela.itemSelectionChanged.connect(self._zaznaczenie_zmienione)
        self._tabela.itemDoubleClicked.connect(lambda _element: self._przejdz())

        self._zdanie_stanu = QLabel(_TEKST_LADOWANIA)
        self._zdanie_stanu.setWordWrap(True)

        self._szczegoly = self._zbuduj_szczegoly()
        self._zdarzenia = self._zbuduj_zdarzenia()
        self._likwidacja = self._zbuduj_likwidacje()
        self._ogloszenie = self._zbuduj_ogloszenie()
        self._przeksztalcenie = SekcjaPrzeksztalcenia(self._kontekst, self._watek, parent=self, miejsce="skrzynka")
        self._przeksztalcenie.setVisible(prowadzi_ksiegi_handlowe(self._cfg))
        self._przeksztalcenie.zapisano.connect(self.odswiez)
        self._zawieszenie = self._zbuduj_zawieszenie()

        self._zbuduj_uklad()

        # Rodzic jest `self`, czyli TEN ekran — trzymany żywy tak długo,
        # jak długo żyje ekran. Rodzic-tymczasowy (np. lokalna zmienna w
        # tej metodzie) kończy się „C++ object already deleted" przy
        # pierwszym `pokaz` wołanym z sygnału, bo Qt zdąży już go
        # skasować.
        self._zaslona = NakladkaZajetosci(self)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        self._watek.router_bledow.zarejestruj(_POL_SKRZYNKA, self._blad)
        self._watek.router_bledow.zarejestruj(_POL_KALENDARZ, self._blad_kalendarza)
        self._watek.router_bledow.zarejestruj(_POL_POTWIERDZ, self._blad_potwierdzenia)
        self._watek.router_bledow.zarejestruj(_POL_PKD, self._blad_potwierdzenia)
        self._watek.router_bledow.zarejestruj(_POL_ZDARZENIE, self._blad_zdarzenia)
        self._watek.router_bledow.zarejestruj(_POL_LIKWIDACJA, self._blad_zdarzenia)
        self._watek.router_bledow.zarejestruj(_POL_ZAWIESZENIE, self._blad_zdarzenia)
        self._watek.router_bledow.zarejestruj(_POL_OGLOSZENIE, self._blad_zdarzenia)
        self._watek.router_bledow.zarejestruj(_POL_ZDARZENIA_WPISANE, self._blad_zdarzenia)
        self._watek.router_bledow.zarejestruj(_POL_WYCOFANIE, self._blad_zdarzenia)
        self._watek.router_bledow.zarejestruj(_POL_ZAWIESZENIA, self._blad_zawieszen)
        self._watek.router_bledow.zarejestruj(_POL_USUN_ZAWIESZENIE, self._blad_potwierdzenia)
        self._watek.router_bledow.zarejestruj(_POL_WZNOW_ZAWIESZENIE, self._blad_potwierdzenia)

        self._ustaw_szczegoly(None)
        self._ustaw_zajety(False)
        self._pokazano_wyniki(False)

    # ------------------------------------------------------------------
    # Budowa układu
    # ------------------------------------------------------------------

    def _zbuduj_szczegoly(self) -> Karta:
        karta = Karta("Szczegóły pozycji")

        self._szczegoly_tytul = QLabel()
        self._szczegoly_tytul.setProperty("rola", "naglowek-karty")
        self._szczegoly_tytul.setWordWrap(True)

        self._pigulka_kategorii = PigulkaStanu(STAN_NIEZNANY, "—")

        gora = QHBoxLayout()
        gora.setSpacing(styl.ODSTEP_S)
        gora.addWidget(self._szczegoly_tytul, 1)
        gora.addWidget(self._pigulka_kategorii, 0, Qt.AlignmentFlag.AlignTop)

        self._szczegoly_zdanie = QLabel()
        self._szczegoly_zdanie.setWordWrap(True)

        self._szczegoly_fakty = QLabel()
        self._szczegoly_fakty.setWordWrap(True)
        self._szczegoly_fakty.setProperty("rola", "podpis")

        self._szczegoly_naprawa = QLabel()
        self._szczegoly_naprawa.setObjectName("skrzynka_naprawa")
        self._szczegoly_naprawa.setWordWrap(True)
        # Polecenie wiersza poleceń ma się dać ZAZNACZYĆ i skopiować —
        # inaczej właściciel przepisuje `python -m eliczydlo ksef
        # rozstrzygnij --proba 17` ręcznie, razem z literówką.
        self._szczegoly_naprawa.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._przycisk_przejdz = QPushButton("Przejdź do ekranu")
        self._przycisk_przejdz.setEnabled(False)
        self._przycisk_przejdz.clicked.connect(self._przejdz)
        self._przycisk_potwierdz = QPushButton("Potwierdź przegląd")
        self._przycisk_potwierdz.setVisible(False)
        self._przycisk_potwierdz.clicked.connect(self._potwierdz_przeglad)
        self._przycisk_pkd = QPushButton("Potwierdź kod PKD")
        self._przycisk_pkd.setVisible(False)
        self._przycisk_pkd.clicked.connect(self._potwierdz_pkd)
        # rola `glowny` — „Przejdź do
        # ekranu: …" jest pierwszorzędną czynnością TEGO panelu (naprawa
        # pozycji, nie samo jej wczytanie). `glowny` ma TAKŻE
        # CTA pustego stanu niżej („Odśwież") — stany są rozłączne (ten
        # przycisk znika razem z `_prawa`, gdy `_pusty_stan` jest na
        # wierzchu), więc reguła jeden-glowny-na-WIDOCZNY-stan trzyma
        # mimo dwóch przycisków z tą rolą w całym drzewie widżetów.
        self._przycisk_przejdz.setProperty("rola", "glowny")

        karta.uklad.addLayout(gora)
        karta.dodaj(self._szczegoly_zdanie)
        karta.dodaj(separator())
        karta.dodaj(self._szczegoly_fakty)
        karta.dodaj(self._szczegoly_naprawa)
        karta.dodaj(self._przycisk_przejdz)
        karta.dodaj(self._przycisk_potwierdz)
        karta.dodaj(self._przycisk_pkd)
        karta.uklad.addStretch(1)
        return karta

    def _zbuduj_uklad(self) -> None:
        pasek_okres = QHBoxLayout()
        pasek_okres.setSpacing(styl.ODSTEP_S)
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch(1)
        pasek_okres.addWidget(self._przycisk_decyzje)
        pasek_okres.addWidget(self._przycisk_rachunek)
        pasek_okres.addWidget(self._przycisk_kalendarz)

        self._lewa = QWidget()
        kolumna_lewa = QVBoxLayout(self._lewa)
        kolumna_lewa.setContentsMargins(0, 0, 0, 0)
        kolumna_lewa.setSpacing(styl.ODSTEP_S)
        kolumna_lewa.addWidget(self._zdanie_stanu)
        kolumna_lewa.addWidget(self._tabela, 1)

        self._prawa = QScrollArea()
        self._prawa.setWidget(self._szczegoly)
        self._prawa.setWidgetResizable(True)
        self._prawa.setFrameShape(QScrollArea.Shape.NoFrame)
        self._prawa.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

        # Stan 3: SIEDEM źródeł
        # policzonych, ŻADNE nic nie zgłasza — jedyne z „czterech zer"
        # docstringu modułu, które dostaje pełny `PustyStan` (ilustracja +
        # plakietka + zdanie + CTA, wzorzec `platnosci_miesiaca.py`).
        # Pozostałe trzy zera (degradacja, pusta zakładka, błąd) MÓWIĄ COŚ
        # INNEGO niż „nic do zrobienia" i nie dostają tego traktowania —
        # patrz `_ustaw_pusty_stan`.
        self._pusty_stan = PustyStan(STAN_INFORMACJA, "pusty-dokumenty")
        przycisk_pusty_cta = QPushButton("Odśwież")
        przycisk_pusty_cta.clicked.connect(self.odswiez)
        # CTA pustego stanu jest niebieskie (`glowny=True`; ten
        # sam wzorzec co faktury_zakup.py): stany są ROZŁĄCZNE (0
        # wierszy → `_przycisk_przejdz` niewidoczny razem z `_prawa`;
        # dane → to CTA niewidoczne razem z `_pusty_stan`), więc OBA
        # przyciski mogą nosić `glowny` — reguła „jeden glowny na
        # WIDOCZNY stan" i tak trzyma, bo nigdy nie są widoczne razem.
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = uklad_przewijany(self)
        uklad.setContentsMargins(
            styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL, styl.ODSTEP_XL
        )
        uklad.setSpacing(styl.ODSTEP_M)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        # Zakładki i pas źródeł na CAŁĄ szerokość treści, nad podziałem na
        # listę i szczegóły. Zmierzone na
        # zrzucie: pięć zakładek z licznikami wewnątrz lewej kolumny
        # (3/5 szerokości okna 1238 px) nie mieści się i `QTabBar` wystawia
        # strzałki przewijania, chowając ostatnią zakładkę „Terminy".
        # Zakładka, do której trzeba doprzewijać, przestaje być widocznym
        # licznikiem, a licznik jest tu całym powodem jej istnienia.
        uklad.addWidget(self._zakladki)
        uklad.addWidget(self._pas_zrodel)
        uklad.addWidget(self._pusty_stan)
        # Lista i szczegóły jedna pod drugą: tabela ma stałe kolumny 710 px, a obok szczegółów zmieściłyby się
        # tylko trzy z pięciu, więc lista dostaje pełną szerokość, a szczegóły idą pod nią.
        uklad.addWidget(self._lewa, 3)
        uklad.addWidget(self._prawa, 2)
        # Formularze zdarzeń, likwidacji i ogłoszenia poza `_lewa`: ta chowa się przy pustej skrzynce,
        # a żadne inne okno nie ma tych czynności (patrz `_zbuduj_zdarzenia`). Jedna kolumna, bo dwa
        # formularze obok siebie nie mieszczą się w 928 px szerokości treści okna 1180 x 820 px.
        uklad.addWidget(self._zdarzenia)
        uklad.addWidget(self._likwidacja)
        uklad.addWidget(self._ogloszenie)
        # Sekcje czynności poza `_lewa`: ta chowa się przy pustej skrzynce, a zapis przekształcenia
        # i usunięcie błędnego zawieszenia nie zależą od tego, czy coś czeka na decyzję.
        uklad.addWidget(self._przeksztalcenie)
        uklad.addWidget(self._zawieszenie)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._lewa.setVisible(pokazano)
        self._prawa.setVisible(pokazano)

    # ------------------------------------------------------------------
    # Pobieranie danych
    # ------------------------------------------------------------------

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu wchodzi do pola okresu. Nic nie czyta: odczyt zleca `odswiez`."""
        self._pole_okres.setText(okres)

    def odswiez(self) -> None:
        """Zleca przeliczenie skrzynki. Wołane z `OknoGlowne
        ._odswiez_dane` (start programu, zmiana roku, zmiana podmiotu)
        i z przycisku „Pokaż"."""
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_SKRZYNKA,
            polecenia.pobierz_skrzynke_pracy,
            self._pole_okres.text(),
        )
        if prowadzi_ksiegi_handlowe(self._cfg):
            self._przeksztalcenie.odswiez()
        self._kontekst.wyslij(self._watek, _POL_ZAWIESZENIA, polecenia.lista_zawieszen)

    def _zapisz_kalendarz(self) -> None:
        """Otwiera dialog zakresu i zleca eksport. TA SAMA funkcja co CLI
        `rozliczenie kalendarz` i strona (`klienci.polecenia.zapisz_kalendarz`).
        Odmowa (zły zakres) wraca przez router błędów jako komunikat, nie
        wyjątek na ekranie."""
        dialog = _DialogKalendarza(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._przycisk_kalendarz.setEnabled(False)
        self._przycisk_pokaz.setEnabled(False)
        self._zaslona.pokaz("Zapisywanie kalendarza…")
        self._kontekst.wyslij(
            self._watek,
            _POL_KALENDARZ,
            polecenia.zapisz_kalendarz,
            dialog.od_tekst(),
            dialog.do_tekst(),
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — wzorzec z pozostałych ekranów.

        Cudza skrzynka pokazana pod nazwą nowej firmy byłaby tu
        szczególnie kosztowna: to jest lista rzeczy, które właściciel ma
        POJECHAĆ ZROBIĆ, więc pomyłka kosztuje nie tylko zmyłkę, ale i
        wykonaną robotę w niewłaściwej księdze."""
        self._skrzynka = None
        self._wyczysc_widok()
        self._zdanie_stanu.setText(_TEKST_LADOWANIA)
        self._pokazano_wyniki(False)
        self._ustaw_zajety(False)

    def _wyczysc_widok(self) -> None:
        self._widoczne = ()
        self._zawieszenia = ()
        self._tabela_zawieszen.setRowCount(0)
        self._tabela_zawieszen.setVisible(False)
        self._zawieszenia_puste.setVisible(False)
        self._tabela.setRowCount(0)
        self._pas_zrodel.clear()
        self._pas_zrodel.setVisible(False)
        self._ustaw_szczegoly(None)

    # ------------------------------------------------------------------
    # Routing wyników
    # ------------------------------------------------------------------

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Sekcja przekształcenia przyjmuje własne odpowiedzi (jej kolejka zleceń), zanim ekran
        # zapyta swoją kolejkę: inaczej odpowiedź sekcji zostałaby cudzym zleceniem.
        if self._przeksztalcenie.obsluguje(id_polecenia):
            self._przeksztalcenie.wynik_gotowy(id_polecenia, wynik)
            return
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SKRZYNKA:
            self._ustaw_zajety(False)
            self._pokaz_skrzynke(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_KALENDARZ:
            self._pokaz_kalendarz(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAWIESZENIA:
            self._pokaz_zawieszenia(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZDARZENIA_WPISANE:
            self._ustaw_zajety(False)
            self._pokaz_liste_zdarzen(wynik)
        elif id_polecenia == _POL_WYCOFANIE:
            self._potwierdzono()
            self._pokaz_zapisane_zdarzenia()
        elif id_polecenia == _POL_ZDARZENIE:
            self._zdarzenie_zapisane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_LIKWIDACJA:
            self._likwidacja_otwarta(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_OGLOSZENIE:
            self._ogloszenie_zapisane(wynik)  # type: ignore[arg-type]
        elif id_polecenia in (
            _POL_POTWIERDZ,
            _POL_PKD,
            _POL_ZAWIESZENIE,
            _POL_USUN_ZAWIESZENIE,
            _POL_WZNOW_ZAWIESZENIE,
        ):
            self._potwierdzono()

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_SKRZYNKA and isinstance(wyjatek, OknoError) and wyjatek.kod == "okno.brak_polaczenia":
            # Brak połączenia to nie czynność użytkownika: skrzynka liczy się z kopii, a certyfikat KSeF
            # zostaje w pasie źródeł jako niesprawdzony. Bez okna błędu, bez stanu 5.
            self._kontekst.wyslij(
                self._watek,
                _POL_SKRZYNKA,
                polecenia.pobierz_skrzynke_pracy_z_kopii,
                self._pole_okres.text(),
            )
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_SKRZYNKA:
            # Stan 5. Lista sprzed błędu NIE MOŻE zostać: pozycja, która
            # zniknęła, znaczy „stan naprawiony", a tu nic naprawione nie
            # zostało — program po prostu nie policzył.
            self._skrzynka = None
            self._wyczysc_widok()
            self._zdanie_stanu.setText(POWOD_BLAD_ODCZYTU)
            # Stan 5 NIGDY nie chowa się za `PustyStan` — inaczej ekran,
            # który jeszcze nie pokazał żadnego wyniku i akurat oberwał
            # błędem odczytu, twierdziłby wizualnie „pierwsze uruchomienie,
            # nic do zrobienia" nad zdaniem „NIE WIADOMO" schowanym pod
            # spodem (patrz „Trzy różne zera" w docstringu modułu — stan 5
            # ma zostać widoczny, nie mylony ze stanem 3).
            self._pokazano_wyniki(True)
        pokaz_blad_domenowy(self, wyjatek)

    def _pokaz_kalendarz(self, wynik: uslugi_kalendarz.KalendarzIcs) -> None:
        self._ustaw_zajety(False)
        QMessageBox.information(
            self, "Kalendarz zapisany", uslugi_kalendarz.opis_wyniku(wynik)
        )

    def _blad_kalendarza(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)


    # ------------------------------------------------------------------
    # Widok
    # ------------------------------------------------------------------

    def _pokaz_skrzynke(self, skrzynka: Skrzynka) -> None:
        self._skrzynka = skrzynka
        self._naglowek.setText(f"Skrzynka pracy — {skrzynka.okres}")
        self._ustaw_etykiety_zakladek(skrzynka)
        self._ustaw_pas_zrodel(skrzynka)
        self._ustaw_pusty_stan(skrzynka)
        self._przefiltruj()

    def _ustaw_pusty_stan(self, skrzynka: Skrzynka) -> None:
        """Wyłącznie stan 3 (SIEDEM źródeł policzonych, ŻADNE nic nie
        zgłasza) dostaje `PustyStan` — dokładnie ten sam warunek, którego
        BRAK odróżnia ostatnią gałąź `_zdanie_dla` od pozostałych trzech.
        `_zdanie_stanu` (w `_lewa`, więc chowany razem z tabelą) i tak
        dostaje to samo zdanie z `_zdanie_dla` — `PustyStan` je powtarza
        na widoku, nie zastępuje jedynego źródła prawdy o jego treści."""
        calkiem_pusto = not skrzynka.pozycje and not skrzynka.bledy_zrodel
        if calkiem_pusto:
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                "Pierwsze uruchomienie",
                f"Nic nie czeka na decyzję w okresie {skrzynka.okres}.",
                "Sprawdzono wszystkie źródła i żadne nic nie zgłasza. To NIE "
                "jest pusta tabela — program naprawdę nic nie znalazł.",
            )
        self._pokazano_wyniki(not calkiem_pusto)

    def _ustaw_etykiety_zakladek(self, skrzynka: Skrzynka) -> None:
        """Napisy zakładek WPROST z `Skrzynka.liczniki` — pięć par w
        kolejności, którą warstwa usług nazywa częścią kontraktu.

        Asercja zamiast cichego dopasowania: rozjazd długości znaczy, że
        `KATEGORIE` się zmieniło, a zakładki nie, i lepiej wywrócić to
        przy pierwszym odświeżeniu niż pokazywać licznik `Terminy` przy
        zakładce `Zablokowane`."""
        assert len(skrzynka.liczniki) == self._zakladki.count(), (
            f"rozjazd zakładek z licznikami usługi: {self._zakladki.count()} "
            f"zakładek, {len(skrzynka.liczniki)} par — porównaj "
            "`uslugi.skrzynka.KATEGORIE` z listą zakładek tego ekranu"
        )
        for numer, (nazwa, ile) in enumerate(skrzynka.liczniki):
            self._zakladki.setTabText(numer, f"{nazwa} ({ile})")

    def _ustaw_pas_zrodel(self, skrzynka: Skrzynka) -> None:
        if not skrzynka.bledy_zrodel:
            self._pas_zrodel.clear()
            self._pas_zrodel.setVisible(False)
            return
        powody = "; ".join(
            f"{nazwa}: {powod}" for nazwa, powod in skrzynka.bledy_zrodel
        )
        ile = len(skrzynka.bledy_zrodel)
        self._pas_zrodel.setText(
            f"⚠ Lista jest NIEPEŁNA — {ile} "
            + ("źródło się nie policzyło" if ile == 1 else "źródeł się nie policzyło")
            + f" ({powody}). To, co widać niżej, jest prawdziwe; nie widać "
            "natomiast tego, co miały wnieść wymienione źródła."
        )
        self._pas_zrodel.setVisible(True)

    def _zakladka_zmieniona(self, _numer: int) -> None:
        self._przefiltruj()

    def _nazwa_zakladki(self) -> str:
        """Nazwa BEZ dopisanego licznika. Zakładki noszą napis „Terminy
        (3)", a `PozycjaSkrzynki.kategoria` brzmi „Terminy" — porównanie
        napisów z ekranu z danymi z usługi wymaga zdjęcia licznika, i to
        jest jedyne miejsce, w którym się to robi."""
        numer = self._zakladki.currentIndex()
        skrzynka = self._skrzynka
        if skrzynka is not None and 0 <= numer < len(skrzynka.liczniki):
            return skrzynka.liczniki[numer][0]
        return WSZYSTKIE if numer <= 0 else KATEGORIE[numer - 1]

    def _przefiltruj(self) -> None:
        skrzynka = self._skrzynka
        if skrzynka is None:
            return
        wybrana = self._nazwa_zakladki()
        if wybrana == WSZYSTKIE:
            self._widoczne = skrzynka.pozycje
        else:
            self._widoczne = tuple(
                p for p in skrzynka.pozycje if p.kategoria == wybrana
            )

        self._tabela.setRowCount(len(self._widoczne))
        for wiersz, pozycja in enumerate(self._widoczne):
            for kolumna, tekst in enumerate(
                (
                    pozycja.termin_tekst or "—",
                    pozycja.tytul,
                    pozycja.zrodlo,
                    pozycja.kategoria,
                    pozycja.waga_napis,
                )
            ):
                element = QTableWidgetItem(tekst)
                element.setToolTip(pozycja.zdanie)
                self._tabela.setItem(wiersz, kolumna, element)

        self._zdanie_stanu.setText(self._zdanie_dla(skrzynka, wybrana))
        # Panel szczegółów przeliczany WPROST, a nie zostawiony sygnałowi
        # `itemSelectionChanged`. Zmierzone: przy przejściu z zakładki
        # `Wszystkie` (12 wierszy, zaznaczony pierwszy) na zakładkę o
        # jednym wierszu `setRowCount(1)` zostawia zaznaczenie na wierszu
        # 0, więc `selectRow(0)` niczego nie ZMIENIA i sygnał nie leci —
        # panel zostawał pusty nad zaznaczonym wierszem. Wywołanie wprost
        # nie zależy od tego, czy zaznaczenie się zmieniło.
        if self._widoczne:
            self._tabela.selectRow(0)
        else:
            self._tabela.clearSelection()
        self._zaznaczenie_zmienione()

    def _zdanie_dla(self, skrzynka: Skrzynka, wybrana: str) -> str:
        """Cztery różne zera, cztery różne zdania — patrz docstring
        modułu. Kolejność gałęzi jest istotna: awaria źródeł unieważnia
        twierdzenie „sprawdzono i nic nie ma", więc musi być sprawdzana
        PRZED nim."""
        if self._widoczne:
            return (
                f"{len(self._widoczne)} z {len(skrzynka.pozycje)} pozycji — "
                "zaznacz wiersz, żeby zobaczyć szczegóły."
                if wybrana != WSZYSTKIE
                else f"{liczba_pozycji_czeka(len(skrzynka.pozycje))} na decyzję."
            )
        if skrzynka.pozycje:
            return (
                f"W kategorii „{wybrana}” nie ma dziś nic. W pozostałych kategoriach "
                f"{liczba_pozycji_czeka(len(skrzynka.pozycje))} — zakładka „{WSZYSTKIE}” "
                "pokazuje wszystkie."
            )
        if skrzynka.bledy_zrodel:
            return (
                "Skrzynka jest pusta, ale NIE jest to potwierdzenie spokoju: "
                "część źródeł nie policzyła się (patrz pas wyżej), więc "
                "program nie wie, czy coś czeka."
            )
        return (
            f"Nic nie czeka na decyzję w okresie {skrzynka.okres}. Sprawdzono "
            "wszystkie źródła i żadne nic nie zgłasza."
        )

    # ------------------------------------------------------------------
    # Panel szczegółów
    # ------------------------------------------------------------------

    def _zaznaczenie_zmienione(self) -> None:
        wiersz = self._tabela.currentRow()
        if 0 <= wiersz < len(self._widoczne) and self._tabela.selectionModel() is not None:
            if self._tabela.selectionModel().hasSelection():
                self._ustaw_szczegoly(self._widoczne[wiersz])
                return
        self._ustaw_szczegoly(None)

    def ustaw_cele_otwieralne(self, cele: frozenset[str]) -> None:
        """Przycisk „Przejdź do ekranu” działa tylko dla celu z tego zbioru. Cel spoza niego
        zostaje wyłączony, bo kliknięcie nie miałoby dokąd prowadzić."""
        self._cele_otwieralne = cele
        self._ustaw_szczegoly(self._zaznaczona)

    def zaznaczona_pozycja(self) -> PozycjaSkrzynki | None:
        """Pozycja pokazana w panelu szczegółów albo `None`."""
        return self._zaznaczona

    def _ustaw_szczegoly(self, pozycja: PozycjaSkrzynki | None) -> None:
        self._zaznaczona = pozycja
        kalendarzowa = self._zaznaczona_kalendarzowa()
        self._przycisk_potwierdz.setVisible(kalendarzowa)
        self._przycisk_pkd.setVisible(self._zaznaczona_pkd())
        self._przycisk_pkd.setEnabled(self._zaznaczona_pkd() and not self._zajety)
        # Zmiana zaznaczenia w czasie zlecenia nie może odblokować przycisku:
        # drugie zlecenie tej samej pozycji skończyłoby się odmową.
        self._przycisk_potwierdz.setEnabled(kalendarzowa and not self._zajety)
        if pozycja is None:
            self._szczegoly_tytul.setText("")
            self._pigulka_kategorii.ustaw(STAN_NIEZNANY, "—")
            self._szczegoly_zdanie.setText(
                "Zaznacz wiersz listy, żeby zobaczyć, co dokładnie czeka i "
                "czym to zdjąć."
            )
            self._szczegoly_fakty.setText("")
            self._szczegoly_naprawa.setText("")
            self._przycisk_przejdz.setText("Przejdź do ekranu")
            self._przycisk_przejdz.setEnabled(False)
            self._przycisk_przejdz.setToolTip("")
            return

        self._szczegoly_tytul.setText(pozycja.tytul)
        self._pigulka_kategorii.ustaw(
            _STAN_KATEGORII.get(pozycja.kategoria, STAN_NIEZNANY), pozycja.kategoria
        )
        self._szczegoly_zdanie.setText(pozycja.zdanie)
        self._szczegoly_fakty.setText(
            f"Źródło: {pozycja.zrodlo} · Waga: {pozycja.waga_napis} · Termin: "
            + (pozycja.termin_tekst or "bez terminu")
        )
        self._szczegoly_naprawa.setText(
            f"Czym to zdjąć: {pozycja.naprawa}" if pozycja.naprawa else ""
        )

        cel = pozycja.cel_nawigacji
        if cel and cel in self._cele_otwieralne:
            self._przycisk_przejdz.setText(f"Przejdź do ekranu: {cel}")
            self._przycisk_przejdz.setEnabled(True)
            self._przycisk_przejdz.setToolTip("")
        elif cel:
            # Usługa nadała etykietę, której okno nie zna dla tej formy prawnej. Przycisk zostaje
            # widoczny i wyłączony z powodem, tak samo jak przy pustym celu.
            self._przycisk_przejdz.setText("Przejdź do ekranu")
            self._przycisk_przejdz.setEnabled(False)
            self._przycisk_przejdz.setToolTip(
                f"Okno nie ma ekranu „{cel}” dla tego podmiotu — zdejmij ją poleceniem "
                "opisanym wyżej."
            )
        else:
            # Pusty `cel_nawigacji` znaczy „tej pozycji nie da się
            # UCZCIWIE przypiąć do ekranu" (docstring `PozycjaSkrzynki`).
            # Przycisk zostaje widoczny i wyłączony z powodem — zniknięcie
            # kontrolki między jednym wierszem a drugim czyta się jak
            # usterka, a nie jak wypowiedź.
            self._przycisk_przejdz.setText("Przejdź do ekranu")
            self._przycisk_przejdz.setEnabled(False)
            self._przycisk_przejdz.setToolTip(
                "Ta pozycja nie wskazuje ekranu — zdejmij ją poleceniem "
                "opisanym wyżej."
            )

    def _potwierdz_przeglad(self) -> None:
        """Potwierdzenie przeglądu pozycji kalendarza publikacji: ta sama usługa
        co CLI i strona (`klienci.polecenia.potwierdz_monitoring`), w wątku bazy."""
        pozycja = self._zaznaczona
        if pozycja is None or not pozycja.identyfikator.startswith(uslugi_monitoring.PREFIKS_POZYCJI):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_POTWIERDZ,
            polecenia.potwierdz_monitoring,
            pozycja.identyfikator,
        )

    def _potwierdz_pkd(self) -> None:
        """Potwierdzenie kodu PKD 2025 — ta sama funkcja co CLI i strona."""
        if self._zajety or not self._zaznaczona_pkd():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_PKD, polecenia.potwierdz_pkd)

    def _zbuduj_zdarzenia(self) -> QGroupBox:
        """Wpis daty zdarzenia podmiotu (KRS, umowa, uchwała). Terminy liczy skrzynka."""
        grupa = QGroupBox("Zdarzenia podmiotu")
        formularz = QFormLayout(grupa)
        # Ani rodzaj, ani data nie są zgadywane: start z pustą pozycją, a zapis bez obu odmawia.
        self._zdarzenie_rodzaj = QComboBox()
        # Opisy rodzajów są długie; minimum liczone z 20 znakami nie pozwala im rozpychać formularza.
        self._zdarzenie_rodzaj.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._zdarzenie_rodzaj.setMinimumContentsLength(20)
        self._zdarzenie_rodzaj.addItem("— wybierz rodzaj —", "")
        for kod, opis in uslugi_zdarzenia.RODZAJE.items():
            self._zdarzenie_rodzaj.addItem(opis, kod)
        self._zdarzenie_data = QDateEdit()
        self._zdarzenie_data.setCalendarPopup(True)
        self._zdarzenie_data.setSpecialValueText("— wpisz datę —")
        self._zdarzenie_data.setDate(self._zdarzenie_data.minimumDate())
        self._zdarzenie_forma = QComboBox()
        self._zdarzenie_forma.addItem("nie dotyczy", "")
        for forma in uslugi_zdarzenia.FORMY_UMOWY:
            self._zdarzenie_forma.addItem(forma, forma)
        self._zdarzenie_kapital = QLineEdit()
        self._zdarzenie_udzial = QLineEdit()
        self._zdarzenie_oplaty = QLineEdit()
        self._zdarzenie_bilans = QLineEdit()
        self._zdarzenie_bilans.setPlaceholderText("RRRR-MM-DD, tylko uchwała")
        formularz.addRow("Rodzaj", self._zdarzenie_rodzaj)
        formularz.addRow("Data", self._zdarzenie_data)
        formularz.addRow("Forma umowy", self._zdarzenie_forma)
        formularz.addRow("Kapitał zakładowy (zł)", self._zdarzenie_kapital)
        formularz.addRow("Najniższy udział (zł)", self._zdarzenie_udzial)
        formularz.addRow("Opłaty S24 (zł)", self._zdarzenie_oplaty)
        formularz.addRow("Dzień bilansowy", self._zdarzenie_bilans)
        self._przycisk_zdarzenie = QPushButton("Zapisz datę")
        self._przycisk_zdarzenie.clicked.connect(self._zapisz_zdarzenie)
        formularz.addRow(self._przycisk_zdarzenie)
        self._wycofanie_wybor = QComboBox()
        self._przycisk_daty = QPushButton("Pokaż zapisane daty")
        self._przycisk_daty.clicked.connect(self._pokaz_zapisane_zdarzenia)
        self._przycisk_wycofaj = QPushButton("Wycofaj wybraną datę")
        self._przycisk_wycofaj.setEnabled(False)
        self._przycisk_wycofaj.clicked.connect(self._wycofaj_zdarzenie)
        formularz.addRow("Zapisana data", self._wycofanie_wybor)
        formularz.addRow(self._przycisk_daty)
        formularz.addRow(self._przycisk_wycofaj)
        return grupa

    def _zapisz_zdarzenie(self) -> None:
        if self._zajety:
            return
        rodzaj = self._zdarzenie_rodzaj.currentData()
        qdata = self._zdarzenie_data.date()
        if not rodzaj or qdata == self._zdarzenie_data.minimumDate():
            QMessageBox.warning(
                self,
                "Zdarzenie podmiotu",
                "Wybierz rodzaj zdarzenia i wpisz jego datę. Program nie zakłada ani rodzaju, ani daty.",
            )
            return
        data = date(qdata.year(), qdata.month(), qdata.day())
        odpowiedz = QMessageBox.question(
            self,
            "Zapis zdarzenia podmiotu",
            f"Zapisać zdarzenie „{self._zdarzenie_rodzaj.currentText()}” z datą {data.isoformat()}? "
            "Datę da się potem wycofać: „Pokaż zapisane daty”, a następnie „Wycofaj wybraną datę”.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZDARZENIE,
            polecenia.zapisz_zdarzenie_podmiotu,
            rodzaj=rodzaj,
            data=data,
            forma=self._zdarzenie_forma.currentData(),
            kapital=self._zdarzenie_kapital.text(),
            udzial=self._zdarzenie_udzial.text(),
            oplaty=self._zdarzenie_oplaty.text(),
            bilans_tekst=self._zdarzenie_bilans.text(),
        )

    def _pokaz_zapisane_zdarzenia(self) -> None:
        """Lista zapisanych dat z numerami wpisów: ta sama funkcja co CLI `zdarzenia lista` i strona."""
        # Zdanie nad tabelą opisuje skrzynkę, a nie ten odczyt, więc zostaje jak było.
        self._ustaw_zajety(True, zdanie_ladowania=False)
        self._kontekst.wyslij(self._watek, _POL_ZDARZENIA_WPISANE, polecenia.zdarzenia_podmiotu_z_id)

    def _pokaz_liste_zdarzen(self, wynik: object) -> None:
        self._wycofanie_wybor.clear()
        for wpis_id, zdarzenie in wynik:  # type: ignore[attr-defined]
            self._wycofanie_wybor.addItem(f"{zdarzenie.rodzaj} z {zdarzenie.data.isoformat()}", wpis_id)
        self._przycisk_wycofaj.setEnabled(self._wycofanie_wybor.count() > 0)

    def _wycofaj_zdarzenie(self) -> None:
        """Wycofuje wybraną datę: ta sama funkcja co CLI `zdarzenia wycofaj` i strona."""
        if self._zajety or self._wycofanie_wybor.currentData() is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYCOFANIE,
            polecenia.wycofaj_zdarzenie,
            wpis_id=int(self._wycofanie_wybor.currentData()),
        )

    def _blad_zdarzenia(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)
        # Zdanie nad tabelą zostało w stanie „Ładowanie…” z chwili zlecenia; czytamy skrzynkę od nowa,
        # jak po błędzie potwierdzenia, zamiast zostawiać je bez odpowiedzi.
        self.odswiez()

    def _zbuduj_likwidacje(self) -> QGroupBox:
        """Otwarcie likwidacji spółki: data, podstawa i, gdy program o nią poprosi, koniec przyjętego roku.
        Zamyka księgi dniem przed datą."""
        grupa = QGroupBox("Otwarcie likwidacji")
        formularz = QFormLayout(grupa)
        # Dzień otwarcia startuje pusty: skraca okres obrotowy, więc program nie podstawia dnia za właściciela.
        self._likwidacja_data = PoleDatyBezWartosciPoczatkowej()
        self._likwidacja_podstawa = QLineEdit()
        self._likwidacja_podstawa.setPlaceholderText("numer uchwały wspólników albo wpis do KRS")
        formularz.addRow("Dzień otwarcia", self._likwidacja_data)
        formularz.addRow("Podstawa", self._likwidacja_podstawa)
        self._likwidacja_koniec_roku = QLineEdit()
        self._likwidacja_koniec_roku.setPlaceholderText("RRRR-MM-DD, tylko gdy program o niego poprosi")
        formularz.addRow("Koniec przyjętego roku obrotowego", self._likwidacja_koniec_roku)
        self._przycisk_likwidacja = QPushButton("Otwórz likwidację…")
        self._przycisk_likwidacja.clicked.connect(self._otworz_likwidacje)
        formularz.addRow(self._przycisk_likwidacja)
        return grupa

    def _otworz_likwidacje(self) -> None:
        """Potwierdzenie, bo operacja skraca okres obrotowy i nie cofa się z poziomu okna."""
        if self._zajety:
            return
        data = self._likwidacja_data.wartosc()
        if data is None:
            QMessageBox.warning(
                self,
                "Otwarcie likwidacji",
                "Wybierz dzień otwarcia likwidacji. Program nie zakłada tej daty.",
            )
            return
        dzien_przed = data - timedelta(days=1)
        # Domyślny przycisk to Nie: Enter nie otwiera likwidacji, tylko świadome Tak.
        odpowiedz = QMessageBox.question(
            self,
            "Otwarcie likwidacji",
            f"Okres obrotowy zostanie skrócony do dnia {dzien_przed.isoformat()}, a od {data.isoformat()} "
            "prowadzone będą księgi likwidacji. Zamknięcie skróconego okresu to osobna czynność. Kontynuować?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_LIKWIDACJA,
            polecenia.otworz_likwidacje,
            data_tekst=data.isoformat(),
            podstawa=self._likwidacja_podstawa.text(),
            koniec_roku_tekst=self._likwidacja_koniec_roku.text().strip() or None,
        )

    def _zbuduj_ogloszenie(self) -> QGroupBox:
        """Data ogłoszenia o otwarciu likwidacji i wezwaniu wierzycieli (KSH art. 279). Od niej liczy się podział majątku."""
        grupa = QGroupBox("Ogłoszenie o otwarciu likwidacji")
        formularz = QFormLayout(grupa)
        # Bez domyślnej daty: wpisana data wyznacza najwcześniejszy podział majątku, więc nie wolno jej zgadywać.
        self._ogloszenie_data = QDateEdit()
        self._ogloszenie_data.setCalendarPopup(True)
        self._ogloszenie_data.setSpecialValueText("— wpisz datę —")
        self._ogloszenie_data.setDate(self._ogloszenie_data.minimumDate())
        formularz.addRow("Data ogłoszenia", self._ogloszenie_data)
        self._przycisk_ogloszenie = QPushButton("Wpisz datę ogłoszenia")
        self._przycisk_ogloszenie.clicked.connect(self._wpisz_ogloszenie)
        formularz.addRow(self._przycisk_ogloszenie)
        return grupa

    def _wpisz_ogloszenie(self) -> None:
        if self._zajety:
            return
        qdata = self._ogloszenie_data.date()
        if qdata == self._ogloszenie_data.minimumDate():
            QMessageBox.warning(
                self,
                "Ogłoszenie o otwarciu likwidacji",
                "Wpisz datę ogłoszenia z dnia jego ukazania się. Program nie zakłada tej daty.",
            )
            return
        data = date(qdata.year(), qdata.month(), qdata.day())
        odpowiedz = QMessageBox.question(
            self,
            "Ogłoszenie o otwarciu likwidacji",
            f"Wpisać ogłoszenie z dnia {data.isoformat()}? Od tej daty liczy się najwcześniejszy podział majątku: "
            f"{uslugi_likwidacja.podzial_najwczesniej(data).isoformat()} (KSH art. 286 § 1). Wpisanej daty nie "
            "poprawia się w wierszu.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_OGLOSZENIE,
            polecenia.wpisz_ogloszenie_likwidacji,
            data_tekst=data.isoformat(),
        )

    def _zbuduj_zawieszenie(self) -> QGroupBox:
        """Zawieszenie działalności: spółka wpisuje je do KRS z datą końca, JDG do CEIDG."""
        grupa = QGroupBox("Zawieszenie działalności")
        uklad = QVBoxLayout(grupa)
        self._tabela_zawieszen = QTableWidget(0, len(_KOLUMNY_ZAWIESZEN))
        self._tabela_zawieszen.setHorizontalHeaderLabels(_KOLUMNY_ZAWIESZEN)
        self._tabela_zawieszen.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_zawieszen.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_zawieszen.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_zawieszen.itemSelectionChanged.connect(self._zawieszenie_zaznaczone)
        self._tabela_zawieszen.setVisible(False)
        self._zawieszenia_puste = QLabel(_BRAK_ZAWIESZEN)
        self._zawieszenia_puste.setWordWrap(True)
        self._zawieszenia_puste.setVisible(False)
        self._przycisk_usun_zawieszenie = QPushButton("Usuń zaznaczony okres…")
        self._przycisk_usun_zawieszenie.setEnabled(False)
        self._przycisk_usun_zawieszenie.clicked.connect(self._usun_zawieszenie)
        self._przycisk_wznow_zawieszenie = QPushButton("Wznów zaznaczony okres…")
        self._przycisk_wznow_zawieszenie.setEnabled(False)
        self._przycisk_wznow_zawieszenie.clicked.connect(self._wznow_zawieszenie)
        uklad.addWidget(self._tabela_zawieszen)
        uklad.addWidget(self._zawieszenia_puste)
        uklad.addWidget(self._przycisk_usun_zawieszenie)
        uklad.addWidget(self._przycisk_wznow_zawieszenie)
        # Warunek z art. 22 ust. 2 stoi nad polami, a nie tylko w odmowie: bez niego pole urlopów nie mówi, po co jest.
        warunek = QLabel(WARUNEK_ART_22)
        warunek.setWordWrap(True)
        uklad.addWidget(warunek)
        formularz = QFormLayout()
        uklad.addLayout(formularz)
        self._zawieszenie_od = QLineEdit()
        self._zawieszenie_od.setPlaceholderText("RRRR-MM-DD")
        self._zawieszenie_do = QLineEdit()
        self._zawieszenie_do.setPlaceholderText("RRRR-MM-DD, puste = bezterminowo (tylko JDG)")
        self._zawieszenie_podstawa = QLineEdit()
        self._zawieszenie_podstawa.setPlaceholderText("np. wpis do KRS albo wniosek CEIDG")
        self._zawieszenie_urlopy = QLineEdit()
        self._zawieszenie_urlopy.setPlaceholderText("nr umowy=rodzaj urlopu, np. 3=wychowawczy; puste, gdy nikogo nie ma w umowie")
        formularz.addRow("Zawieszenie od", self._zawieszenie_od)
        formularz.addRow("Zawieszenie do", self._zawieszenie_do)
        formularz.addRow("Podstawa", self._zawieszenie_podstawa)
        formularz.addRow("Urlopy pracowników (art. 22 ust. 2)", self._zawieszenie_urlopy)
        self._przycisk_zawieszenie = QPushButton("Zapisz zawieszenie")
        self._przycisk_zawieszenie.clicked.connect(self._zapisz_zawieszenie)
        formularz.addRow(self._przycisk_zawieszenie)
        return grupa

    def _zapisz_zawieszenie(self) -> None:
        if self._zajety:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAWIESZENIE,
            polecenia.zapisz_zawieszenie,
            od_tekst=self._zawieszenie_od.text(),
            do_tekst=self._zawieszenie_do.text(),
            podstawa=self._zawieszenie_podstawa.text(),
            urlopy_tekst=self._zawieszenie_urlopy.text(),
        )

    def _otworz_decyzje(self) -> None:
        """Dialog decyzji organu o ratach; okno trzyma go przy życiu, bo odpowiedzi wątku idą do niego."""
        if self._dialog_decyzji is None:
            self._dialog_decyzji = DialogDecyzjeOrganu(self._cfg, self._watek, self)
        self._dialog_decyzji.exec()

    def _otworz_rachunek_vat(self) -> None:
        """Rachunek VAT (wnioski i zapłaty z rachunku VAT); okno trzyma dialog przy życiu z tego samego powodu."""
        okres = self._pole_okres.text().strip()
        if self._dialog_rachunku is None:
            self._dialog_rachunku = DialogRachunekVat(self._cfg, self._watek, self, okres=okres)
        # Dialog żyje w oknie, więc miesiąc ekranu przekazujemy przy każdym otwarciu, nie tylko przy budowie.
        self._dialog_rachunku.ustaw_okres_ekranu(okres)
        self._dialog_rachunku.exec()

    def _potwierdzono(self) -> None:
        self._ustaw_zajety(False)
        self.odswiez()

    def _zdarzenie_zapisane(self, zdarzenie: uslugi_zdarzenia.Zdarzenie) -> None:
        self._potwierdzono()
        # Formularz się czyści: pola z poprzednim wpisem wysłałyby ten sam zapis drugi raz.
        self._zdarzenie_rodzaj.setCurrentIndex(0)
        self._zdarzenie_data.setDate(self._zdarzenie_data.minimumDate())
        self._zdarzenie_forma.setCurrentIndex(0)
        for pole in (self._zdarzenie_kapital, self._zdarzenie_udzial, self._zdarzenie_oplaty, self._zdarzenie_bilans):
            pole.clear()
        tekst = f"Zapisano: {uslugi_zdarzenia.RODZAJE[zdarzenie.rodzaj]} z datą {zdarzenie.data.isoformat()}."
        if zdarzenie.bilans is not None:
            tekst += f" Dzień bilansowy: {zdarzenie.bilans.isoformat()}."
        QMessageBox.information(self, "Zdarzenie podmiotu", tekst)

    def _likwidacja_otwarta(self, wynik: uslugi_likwidacja.WynikOtwarcia) -> None:
        self._potwierdzono()
        self._likwidacja_podstawa.clear()
        self._likwidacja_koniec_roku.clear()
        # Te same dwie informacje co CLI `ksiegi likwidacja otworz`: czy okres przed otwarciem czeka na
        # zamknięcie oraz ile dekretów przeszło do okresu likwidacji.
        if wynik.okres_przed_zamkniety:
            stan_przed = "Był już zamknięty."
        else:
            stan_przed = "Jest nadal otwarty: zamknij go przyciskiem „Zamknij okres…”."
        zdanie_dekrety = (
            f" Dekrety z datą od dnia otwarcia przypisane do okresu likwidacji: {wynik.przeniesione_dekrety}."
            if wynik.przeniesione_dekrety
            else ""
        )
        QMessageBox.information(
            self,
            "Otwarcie likwidacji",
            f"Otwarto likwidację z dniem {wynik.data_otwarcia.isoformat()}. "
            f"Okres „{wynik.okres_przed_nazwa}” kończy się {wynik.ostatni_dzien_okresu_przed.isoformat()}. "
            f"{stan_przed} "
            f"Okres likwidacji „{wynik.okres_likwidacji_nazwa}” trwa do {wynik.koniec_okresu_likwidacji.isoformat()}."
            f"{zdanie_dekrety}",
        )

    def _ogloszenie_zapisane(self, wynik: uslugi_likwidacja.WynikOgloszenia) -> None:
        self._potwierdzono()
        self._ogloszenie_data.setDate(self._ogloszenie_data.minimumDate())
        QMessageBox.information(
            self,
            "Ogłoszenie o otwarciu likwidacji",
            f"Wpisano ogłoszenie z dnia {wynik.data_ogloszenia.isoformat()}. "
            f"Podział majątku najwcześniej {wynik.podzial_najwczesniej.isoformat()} (KSH art. 286 § 1).",
        )

    def _blad_potwierdzenia(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)
        # Odmowa (pozycja już nie jest w skrzynce) znaczy, że lista na ekranie
        # jest nieaktualna: czytamy ją od nowa, zamiast zostawiać znikniętą pozycję.
        self.odswiez()

    def _pokaz_zawieszenia(self, zawieszenia: tuple[Zawieszenie, ...]) -> None:
        self._zawieszenia = tuple(zawieszenia)
        self._tabela_zawieszen.setRowCount(len(self._zawieszenia))
        for wiersz, z in enumerate(self._zawieszenia):
            do_tekst = z.do.isoformat() if z.do else "odwołania"
            for kolumna, tekst in enumerate((str(z.id), z.od.isoformat(), do_tekst, z.podstawa)):
                self._tabela_zawieszen.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._zawieszenia_puste.setText(_BRAK_ZAWIESZEN)
        self._zawieszenia_puste.setVisible(not self._zawieszenia)
        self._tabela_zawieszen.setVisible(bool(self._zawieszenia))
        self._zawieszenie_zaznaczone()

    def _blad_zawieszen(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Nieodczytana lista nie jest pusta: napis mówi, że nie wiadomo, a nie że nic nie ma.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._zawieszenia = ()
        self._tabela_zawieszen.setRowCount(0)
        self._tabela_zawieszen.setVisible(False)
        self._zawieszenia_puste.setText("Nie udało się odczytać okresów zawieszenia, więc nie wiadomo, co jest wpisane.")
        self._zawieszenia_puste.setVisible(True)
        self._zawieszenie_zaznaczone()
        pokaz_blad_domenowy(self, wyjatek)

    def _zaznaczone_zawieszenie(self) -> Zawieszenie | None:
        indeksy = self._tabela_zawieszen.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._zawieszenia[wiersz] if wiersz < len(self._zawieszenia) else None

    def _zawieszenie_zaznaczone(self, *_: object) -> None:
        zaznaczone = self._zaznaczone_zawieszenie() is not None
        self._przycisk_usun_zawieszenie.setEnabled(zaznaczone and not self._zajety)
        self._przycisk_wznow_zawieszenie.setEnabled(zaznaczone and not self._zajety)

    def _wznow_zawieszenie(self) -> None:
        # Wznowienie kończy okres dzień przed datą wpisaną przez człowieka; ta sama funkcja co CLI
        # `podatki zawieszenie wznow` i strona. Program nie zgaduje daty wznowienia.
        zawieszenie = self._zaznaczone_zawieszenie()
        if self._zajety or zawieszenie is None:
            return
        data, ok = QInputDialog.getText(
            self,
            "Wznowienie działalności",
            "Pierwszy dzień wykonywania działalności, RRRR-MM-DD. Okres kończy się dzień przed nim.",
        )
        if not ok or not data.strip():
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WZNOW_ZAWIESZENIE,
            polecenia.wznow_zawieszenie,
            opis=f"Wznowienie działalności w zawieszeniu nr {zawieszenie.id}.",
            zawieszenie_id=zawieszenie.id,
            data_wznowienia_tekst=data.strip(),
        )

    def _usun_zawieszenie(self) -> None:
        # Usunięcie okresu zmienia to, co program wie o zawieszeniu, więc idzie po potwierdzeniu.
        zawieszenie = self._zaznaczone_zawieszenie()
        if self._zajety or zawieszenie is None:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Usunięcie zawieszenia",
            f"Usunąć okres zawieszenia nr {zawieszenie.id} (od {zawieszenie.od.isoformat()})? "
            "Zapis zostaje w dzienniku zdarzeń.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USUN_ZAWIESZENIE,
            polecenia.usun_zawieszenie,
            opis=f"Usunięcie zawieszenia nr {zawieszenie.id}.",
            zawieszenie_id=zawieszenie.id,
        )

    def _przejdz(self) -> None:
        pozycja = self._zaznaczona
        if pozycja is None or not pozycja.cel_nawigacji:
            return
        self.zadano_ekran.emit(pozycja.cel_nawigacji)

    # ------------------------------------------------------------------
    # Stan kontrolek
    # ------------------------------------------------------------------

    def _zaznaczona_pkd(self) -> bool:
        pozycja = self._zaznaczona
        return pozycja is not None and pozycja.identyfikator == IDENTYFIKATOR_PKD

    def _zaznaczona_kalendarzowa(self) -> bool:
        pozycja = self._zaznaczona
        return pozycja is not None and pozycja.identyfikator.startswith(uslugi_monitoring.PREFIKS_POZYCJI)

    def _ustaw_zajety(self, zajety: bool, *, zdanie_ladowania: bool = True) -> None:
        self._zajety = zajety
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)
        self._przycisk_kalendarz.setEnabled(not zajety)
        # Drugi klik w czasie zlecenia wysłałby drugie potwierdzenie tej samej
        # pozycji i skończyłby się odmową „pozycja nieaktualna”.
        self._przycisk_potwierdz.setEnabled(not zajety and self._zaznaczona_kalendarzowa())
        self._przycisk_pkd.setEnabled(not zajety and self._zaznaczona_pkd())
        self._przycisk_zdarzenie.setEnabled(not zajety)
        self._przycisk_usun_zawieszenie.setEnabled(not zajety and self._zaznaczone_zawieszenie() is not None)
        self._przycisk_wznow_zawieszenie.setEnabled(not zajety and self._zaznaczone_zawieszenie() is not None)
        if zajety:
            if zdanie_ladowania:
                self._zdanie_stanu.setText(_TEKST_LADOWANIA)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._zaslona.ukryj()
