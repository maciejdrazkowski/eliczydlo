"""Ekran Podatki (wiersz 7): zaliczka
PIT-36L narastająco, składka zdrowotna, kwota do przelewu i
mikrorachunek, dane do DRA, PIT-36L roczny.

Wątek interfejsu (ten moduł) NIGDY nie dotyka bazy i NIGDY nie liczy
żadnej kwoty samo — wszystkie wartości pokazane tu
pochodzą z `uslugi.podatki.dane_zaliczki` i `podatki.pit36l_roczny.wylicz`
(przez `gui.polecenia`), wołanych na wątku roboczym (`self._watek
.wykonaj`), tak samo jak pozostałe ekrany.

"Składki społeczne wynoszą zero" (zbieg tytułów z umową o pracę, kod
05 10) jest tu POKAZANE jako założenie programu z wyjaśnieniem
(`DaneZaliczki.skladki_spoleczne_wyjasnienie`, już napisane pod odbiorcę
w oknie przez `uslugi.podatki`), nie jako pusta rubryka wyglądająca na
błąd. Przy innym kodzie tytułu usługa odmawia, a ekran pokazuje odmowę.

`podatki.stawki.czy_dostepne(rok)` (ten sam moduł, ta sama funkcja co
`gui.screens.ustawienia.EkranUstawienia`) gate'uje obliczenia — brak
stawek dla wybranego roku pokazuje komunikat zamiast próby liczenia
.

## Stan 3 (pusty pierwotny) — cztery tabele, cztery różne przyczyny

Pusta tabela niesie zdanie zamiast
gołej ramki. Na tym ekranie pustka ma cztery różne powody i każdy ma
własne zdanie: ewidencja wpłat czeka na odpowiedź kaskady
(`_ZDANIE_WPLATY_WCZYTYWANIE`, stan 1), tabela "Płatności" i karta "Jak
obliczono składkę?" czekają na własny przycisk
(`_ZDANIE_PLATNOSCI_NIEPOLICZONE`, `_ZDANIE_WYLICZENIE_NIEPOLICZONE`),
a tabela "Płatności" po zmianie ewidencji jest NIEAKTUALNA, nie pusta
(`_ZDANIE_PLATNOSCI_NIEAKTUALNE`). Tabela miesięczna składki miała swoje
zdanie od początku (`_etykieta_miesiace_skladki_puste`).

Gałęzi "wynik wrócił pusty" NIE MA przy `_pokaz_dane_platnosci` ani
`_pokaz_dane_skladki_zdrowotnej` — zmierzone w `uslugi/podatki.py`:
`dane_platnosci` zwraca zawsze trzy zobowiązania, `dane_skladki_
zdrowotnej.wyliczenie` buduje się ze stałej krotki rubryk. Taka gałąź
byłaby martwym kodem udającym pokrycie stanu, którego nic nie wywoła.
Wyjątek od zasady „pusta tabela ustępuje wyjaśnieniu” dla
tych dwóch tabel jest świadomy —
`_tabela_wplat` (jedyna z czterech z PRAWDZIWYM cyklem pusto/pełno)
ma `PustyStan`, te dwie zostają przy zdaniu
opisanym wyżej, bo pustego wyniku nigdy nie zobaczą.

Stan 6 (usługa zewnętrzna niedostępna) tego ekranu NIE DOTYCZY —
cały ekran liczy wyłącznie z bazy
lokalnej."""

from __future__ import annotations

from datetime import date

from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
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
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.bledy import OdpytywanieUPOError
from eliczydlo.gui.dialogi_edeklaracje import (
    NIE_JEST_ZLOZENIEM,
    WysylkaTestowaEDeklaracjiDialog,
    opis_wyniku,
)
from eliczydlo.gui.dialogi_dra_kedu import PanelDraKedu
from eliczydlo.gui.dialogi_dra_rca import PanelDraRcaPlatnika
from eliczydlo.gui.dialogi_pit36_xml import PanelXmlPit36
from eliczydlo.gui.dialogi_pit36l_xml import PanelXmlPit36l
from eliczydlo.gui.dialogi_wspolnik import PanelWspolnika
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera, opis_pliku
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    EtykietaElidowana,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji, dolna_granica_roku
from eliczydlo.uslugi import okres as uslugi_okres
from eliczydlo.gui.uklady import uklad_przewijany
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import PlikZLaptopa
from eliczydlo.podatki.pit36l_roczny import DaneRoczneP36L
from eliczydlo.podatki.stawki import czy_dostepne
from eliczydlo.uslugi.edeklaracje import WynikWyslania
from eliczydlo.uslugi.podatki import DaneSkladkiZdrowotnej, DaneZaliczki, DanePlatnosci, WynikZapisuWplaty, ZeznaniePit36LXml
from eliczydlo.uslugi.os_podatkow import DaneOsiPodatkow

_POL_ZALICZKA = "podatki_zaliczka"
_POL_ZAPISZ_ZALICZKA = "podatki_zapisz_zaliczka"
_POL_PIT36L = "podatki_pit36l"
_POL_ZAPISZ_PIT36L = "podatki_zapisz_pit36l"
_POL_WPLATY_LISTA = "podatki_wplaty_lista"
_POL_WPLATA_ZAPISZ = "podatki_wplata_zapisz"
_POL_WPLATA_USUN = "podatki_wplata_usun"
_POL_WPLATA_PRZEKLASYFIKUJ = "podatki_wplata_przeklasyfikuj"
_POL_ZWROT_NADPLATY_ZAPISZ = "podatki_zwrot_nadplaty_zapisz"
_POL_ZWROT_NADPLATY_USUN = "podatki_zwrot_nadplaty_usun"
_POL_WPLATY_ZWROTOW = "podatki_wplaty_zwrotow"
_POL_PLATNOSCI = "podatki_platnosci"
_POL_SKLADKA_ZDROWOTNA = "podatki_skladka_zdrowotna"
_POL_ZRODLA_REGULY = "podatki_zrodla_reguly"
_POL_ZAPISZ_SKLADKA = "podatki_zapisz_skladka"
_POL_EDEKLARACJE_WYSLIJ = "podatki_edeklaracje_wyslij_test"
_POL_EDEKLARACJE_STATUS = "podatki_edeklaracje_status_test"
_POL_OS_PODATKOW = "podatki_os_podatkow"
#: Polecenia liczone za miesiąc z nagłówka; odpowiedź za inny miesiąc jest odrzucana.
_POLECENIA_MIESIECZNE = frozenset({_POL_ZALICZKA, _POL_PLATNOSCI, _POL_SKLADKA_ZDROWOTNA})

#: Kolejność kolumn tabeli ewidencji — id trzymany w danych pierwszej
#: kolumny (Qt.UserRole), nie pokazywany jako liczba do przepisywania.
_KOL_WPLATY = ("Data przelewu", "Za okres", "Kwota", "Rodzaj", "Uwagi", "Okres obrotowy")
_KOL_ZWROTOW = ("Za okres", "Rodzaj", "Data", "Kwota", "Sposób")

#: Kolumny tabeli „Płatności" — świadomie BEZ kolumny „Rachunek"
#: z prawdziwym numerem: `Zobowiazanie.instrukcja_rachunku` niesie
#: zdanie zamiast numeru (`uslugi.podatki.dane_platnosci`), inaczej niż
#: krok 6 kreatora „Rozliczenie miesiąca". `status` jest już gotowym
#: polskim napisem z domeny — bez osobnej mapy etykiet.
_KOL_PLATNOSCI = (
    "Zobowiązanie",
    "Kwota",
    "Wpłacono",
    "Do zapłaty",
    "Termin płatności",
    "Status",
    "Odbiorca",
    "Instrukcja dot. rachunku",
)

#: Kolumny karty „Jak obliczono składkę?” — czwarta,
#: bez nagłówka, niesie przycisk `Pokaż źródła ›` na wierszach, gdzie
#: `RubrykaWyliczenia.klucz` jest niepuste (trzy pierwsze
#: rubryki). `setCellWidget`, nie `QTableWidgetItem` — to jedyny sposób
#: osadzić przycisk W wierszu tabeli w Qt.
_KOL_WYLICZENIE_SKLADKI = ("Rubryka", "Wartość", "Źródło reguły", "")

#: Kolumny tabeli „Składka zdrowotna — miesiąc po miesiącu" — ten sam
#: kształt co `WierszMiesiacaSkladki`.
_KOL_MIESIACE_SKLADKI = (
    "Miesiąc",
    "Podstawa wymiaru",
    "Stopa",
    "Składka należna",
    "Wpłacono",
    "Do zapłaty",
    "Termin płatności",
    "Status płatności",
)

#: Kolumny tabeli osi progów roku — jeden wiersz na próg. „Zużycie" niesie
#: już złożony napis „X z Y zł" (okno formatuje DECYMALE z domeny, nie liczy:
#: różnica i tak jest policzona w `uslugi.os_podatkow` jako `zapas_do_progu`).
_KOL_OS_PODATKOW = ("Próg", "Status", "Zużycie", "Zapas", "Prognoza", "Powód / zastrzeżenie")

#: Stan pusty tabeli osi — ta sama konwencja zdań co dwie tabele niżej:
#: pusta ramka nie może czytać się jak „policzone: nic".
_ZDANIE_OS_NIEPOLICZONE = (
    "Oś progów nie jest jeszcze policzona — wpisz rok (RRRR) i kliknij "
    "„Pokaż oś”. Pusta tabela nie znaczy „brak progów”."
)

# Stan 3
#: dwóch tabel tego ekranu, które NIE ładują się same: „Płatności"
#: (`_POL_PLATNOSCI`) i „Jak obliczono składkę?" (`_POL_SKLADKA_ZDROWOTNA`)
#: czekają na własny przycisk — `EkranPodatki.odswiez` ciągnie WYŁĄCZNIE
#: ewidencję wpłat. Pusta ramka jest tu więc stanem długotrwałym, a nie
#: chwilą między zleceniem a odpowiedzią, i bez zdania czyta się jak
#: „policzone: nic do zapłaty" — czyli jako WARTOŚĆ, której zasada programu
#: zabrania podstawiać pod brak danych.
_ZDANIE_PLATNOSCI_NIEPOLICZONE = (
    "Zobowiązania tego miesiąca nie są jeszcze policzone — wpisz miesiąc "
    "(RRRR-MM) i kliknij „Pokaż płatności”. Pusta tabela nie znaczy „nic do "
    "zapłaty”."
)

#: Ta sama tabela po zmianie ewidencji wpłat. `_uniewaznij_wyliczenia`
#: czyści ją, bo „wpłacono" liczy się z tej samej ewidencji — bez zdania
#: właściciel widziałby pustą tabelę tam, gdzie chwilę wcześniej były
#: kwoty, i nie miałby jak odróżnić „wyzerowało się" od „nieaktualne".
_ZDANIE_PLATNOSCI_NIEAKTUALNE = (
    "Ewidencja wpłat zmieniła się — zobowiązania pokazane wcześniej są już "
    "nieaktualne. Kliknij „Pokaż płatności” ponownie."
)

#: Karta „Jak obliczono składkę?" przed pierwszym przeliczeniem. Trzecie
#: z trzech zdań stanu pustego wymienionych w kontrakcie
#: — dwa pozostałe już są: tabela miesięczna
#: (`_etykieta_miesiace_skladki_puste`) i karta wpłat
#: (`_etykieta_podsumowanie_wplat`).
_ZDANIE_WYLICZENIE_NIEPOLICZONE = (
    "Składka za ten miesiąc nie jest jeszcze policzona — wpisz miesiąc "
    "(RRRR-MM) i kliknij „Przelicz składkę”, żeby zobaczyć, z czego wynika "
    "kwota."
)

#: Stan 1 (Ładowanie) ewidencji wpłat po przełączeniu podmiotu. W
#: odróżnieniu od dwóch tabel wyżej ta JEST odświeżana kaskadą
#: (`okno_glowne.py::_odswiez_dane` -> `EkranPodatki.odswiez`), więc
#: prawdziwym zdaniem jest „wczytuję", nie „kliknij". Pułapka:
#: puste podsumowanie w tym miejscu czytałoby się jak „sprawdzone, wpłat
#: nie ma" o podmiocie, którego program jeszcze nie odczytał.
_ZDANIE_WPLATY_WCZYTYWANIE = "Wczytywanie ewidencji wpłat…"

#: Minimum, poniżej którego etykiety-podsumowania (`_etykieta_sumy` niżej)
#: nie mają prawa spaść — tyle, ile trzeba na kilka znaków i wielokropek,
#: żeby kolumna `QFormLayout` nigdy nie wymuszała więcej miejsca, niż
#: naprawdę jest, ale etykieta nie znikała do zera. Ta sama wielkość rzędu
#: co `styl.SZEROKOSC_MARKI_MIN` (56 px) dla marki w nagłówku — ten plik
#: nie importuje `styl.py` po tę jedną stałą, żeby nie wiązać czterech
#: niezależnych `QFormLayout` z zależnością, której nie potrzebują gdzie
#: indziej.
_SZEROKOSC_ETYKIETY_SUMY_MIN = 60


def _etykieta_sumy(tekst: str) -> EtykietaElidowana:
    """Pogrubiona etykieta „podsumowania" jednej sekcji `QFormLayout"
: zmierzone `zrzuty_1180.py`-podobnym pomiarem NA 1180×820 Z
    NAŁOŻONYM `styl.arkusz`, że cztery takie etykiety — „Zaliczka do
    zapłaty (mikrorachunek)" (potrzeba 268 px, miała 228), „Do zapłaty
    razem" (163 vs 111), „Składka zdrowotna do zapłaty" (237 vs 188) i
    „Dopłata / zwrot" (152 vs 101) — są jedynymi uciętymi etykietami na
    tym ekranie. Zwykły `QLabel` bez zawijania ucina tekst W POŁOWIE
    ZNAKU, bez wielokropka i bez śladu, skąd wziąć resztę.

    `powloka.EtykietaElidowana` już rozwiązuje dokładnie ten problem dla
    marki w nagłówku okna — ta funkcja go tu WOŁA, nie odtwarza.
    Pogrubienie idzie przez `QFont.setBold`, NIE przez `<b>...</b>`:
    `EtykietaElidowana` mierzy i skraca własny tekst jako PROSTY napis
    (`QFontMetrics.elidedText`), więc znaczniki HTML wewnątrz napisu
    liczyłyby się jako widoczne znaki i mogłyby zostać przecięte
    wielokropkiem w połowie tagu — ten sam napis wyglądałby wtedy jak
    złamany kod, nie jak skrócone zdanie."""
    etykieta = EtykietaElidowana(tekst, _SZEROKOSC_ETYKIETY_SUMY_MIN)
    czcionka = etykieta.font()
    czcionka.setBold(True)
    etykieta.setFont(czcionka)
    return etykieta


def _wysokosc_tabeli(wiersze: int) -> int:
    """Naprawa: wysokość N wierszy WPROST z tokenów
    (`styl.WYSOKOSC_NAGLOWKA_TABELI`, `styl.WYSOKOSC_WIERSZA_TABELI` —
    te same, których używa `powloka.zastosuj_wyglad_tabeli`), nie z
    osobnej liczby pikseli dobranej na oko dla każdej z czterech tabel
    tego ekranu. Zmiana `WYSOKOSC_WIERSZA_TABELI` w `styl.py` przesuwa
    teraz te limity razem z resztą programu, zamiast zostawiać je w
    tyle."""
    return styl.WYSOKOSC_NAGLOWKA_TABELI + wiersze * styl.WYSOKOSC_WIERSZA_TABELI


class EkranPodatki(QWidget):
    def __init__(
        self, cfg: Konfiguracja, watek: WatekBazy, stan: StanAplikacji, parent=None
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._okres_miesiaca = uslugi_okres.miesiac_startowy(cfg, date.today())
        #: Miesiąc, za który poszło każde zlecenie miesięczne (zaliczka, płatności, składka). Odpowiedź wchodzi na ekran,
        #: gdy pole tego miesiąca nadal pokazuje ten sam miesiąc.
        self._miesiac_zlecen: dict[object, str] = {}
        #: Rok, za który zlecono oś progów (pole roku może się zmienić przed odpowiedzią).
        self._rok_zlecenia_os: int | None = None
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
        self._stan = stan

        # Ten ekran ma najwięcej treści ze wszystkich: zaliczka, dwa
        # zastrzeżenia prawne, ewidencja wpłat z tabelą i PIT-36L roczny.
        # Bez przewijania `QFormLayout` zgniata rubryki do nieczytelnej
        # kaszy, gdy okno jest niższe niż suma sekcji. Zawartość idzie więc
        # w przewijaniu ekranu, a nie wprost w widget.
        uklad = uklad_przewijany(self)
        uklad.addWidget(naglowek_ekranu("Podatki"))

        # --- Zaliczka PIT narastająco ---

        self._pole_miesiac = QLineEdit(QDate.currentDate().toString("yyyy-MM"))
        self._pole_miesiac.setToolTip("Miesiąc, za który liczona jest zaliczka (format RRRR-MM).")
        self._przycisk_przelicz = QPushButton("Przelicz zaliczkę")
        self._przycisk_zapisz_zaliczke = QPushButton("Zapisz wydruk (.md)")
        self._przycisk_zapisz_zaliczke.setEnabled(False)

        pasek_miesiac = QHBoxLayout()
        pasek_miesiac.addWidget(QLabel("Miesiąc (RRRR-MM):"))
        pasek_miesiac.addWidget(self._pole_miesiac)
        pasek_miesiac.addWidget(self._przycisk_przelicz)
        pasek_miesiac.addStretch()
        pasek_miesiac.addWidget(self._przycisk_zapisz_zaliczke)

        self._etykieta_skladki_spoleczne = QLabel()
        self._etykieta_skladki_spoleczne.setWordWrap(True)
        self._etykieta_skladki_spoleczne.setObjectName("podatki_skladki_spoleczne_wyjasnienie")

        self._etykieta_przychod = QLabel()
        self._etykieta_koszty = QLabel()
        self._etykieta_dochod = QLabel()
        self._etykieta_skladka_zdrowotna_miesiac = QLabel()
        self._etykieta_skladka_zdrowotna_narastajaco = QLabel()
        self._etykieta_odliczenie = QLabel()
        self._etykieta_zaliczka_narastajaco = QLabel()
        self._etykieta_zaliczka_zaplacona = QLabel()
        self._etykieta_zaliczka_do_zaplaty = QLabel()
        self._etykieta_zaliczka_do_zaplaty.setObjectName("podatki_zaliczka_do_zaplaty")
        self._etykieta_mikrorachunek = QLabel()
        self._etykieta_mikrorachunek.setWordWrap(True)
        self._etykieta_dra = QLabel()
        self._etykieta_dra.setWordWrap(True)
        self._etykieta_zastrzezenie_skladka = QLabel()
        self._etykieta_zastrzezenie_skladka.setWordWrap(True)
        self._etykieta_zastrzezenie_skladka.setObjectName(
            "podatki_zastrzezenie_skladka_zdrowotna"
        )
        self._etykieta_zastrzezenie_zaliczki = QLabel()
        self._etykieta_zastrzezenie_zaliczki.setWordWrap(True)
        self._etykieta_zastrzezenie_zaliczki.setObjectName("podatki_zastrzezenie_zaliczki")

        formularz_zaliczka = QFormLayout()
        formularz_zaliczka.addRow("Przychód narastająco:", self._etykieta_przychod)
        formularz_zaliczka.addRow("Koszty narastająco:", self._etykieta_koszty)
        formularz_zaliczka.addRow("Dochód narastająco:", self._etykieta_dochod)
        formularz_zaliczka.addRow("Składka zdrowotna (miesiąc):", self._etykieta_skladka_zdrowotna_miesiac)
        formularz_zaliczka.addRow(
            "Składka zdrowotna należna narastająco:",
            self._etykieta_skladka_zdrowotna_narastajaco,
        )
        formularz_zaliczka.addRow(
            "Odliczenie składki zdrowotnej (limit roczny):", self._etykieta_odliczenie
        )
        formularz_zaliczka.addRow("Zaliczka narastająco:", self._etykieta_zaliczka_narastajaco)
        formularz_zaliczka.addRow("Zaliczka należna za poprzednie miesiące:", self._etykieta_zaliczka_zaplacona)
        formularz_zaliczka.addRow(
            _etykieta_sumy("Zaliczka do zapłaty (mikrorachunek):"),
            self._etykieta_zaliczka_do_zaplaty,
        )

        grupa_zaliczka = QGroupBox("Zaliczka PIT narastająco i DRA")
        uklad_grupy_zaliczka = QVBoxLayout(grupa_zaliczka)
        uklad_grupy_zaliczka.addLayout(pasek_miesiac)
        uklad_grupy_zaliczka.addWidget(self._etykieta_skladki_spoleczne)
        uklad_grupy_zaliczka.addLayout(formularz_zaliczka)
        uklad_grupy_zaliczka.addWidget(self._etykieta_mikrorachunek)
        uklad_grupy_zaliczka.addWidget(self._etykieta_dra)
        uklad_grupy_zaliczka.addWidget(self._etykieta_zastrzezenie_skladka)
        uklad_grupy_zaliczka.addWidget(self._etykieta_zastrzezenie_zaliczki)
        uklad.addWidget(grupa_zaliczka)

        # --- Płatności ---
        #
        # Świadomie NIE ten sam kształt co krok 6 kreatora „Rozliczenie
        # miesiąca" (`gui.screens.platnosci_miesiaca.EkranPlatnosciMiesiaca`):
        # tu w miejscu rachunku stoi zdanie (`Zobowiazanie.instrukcja_
        # rachunku`), nie wyliczony numer, i `status` jest już gotowym
        # polskim napisem z domeny, bez osobnej mapy etykiet — patrz
        # `uslugi.podatki.dane_platnosci` i `gui.polecenia.pobierz_dane_
        # platnosci` dla uzasadnienia. Różnicy między tymi dwoma miejscami
        # nie wolno zacierać.

        self._pole_miesiac_platnosci = QLineEdit(QDate.currentDate().toString("yyyy-MM"))
        self._pole_miesiac_platnosci.setToolTip(
            "Miesiąc, za który pokazywane są zobowiązania (format RRRR-MM)."
        )
        self._przycisk_pokaz_platnosci = QPushButton("Pokaż płatności")

        pasek_platnosci = QHBoxLayout()
        pasek_platnosci.addWidget(QLabel("Miesiąc (RRRR-MM):"))
        pasek_platnosci.addWidget(self._pole_miesiac_platnosci)
        pasek_platnosci.addWidget(self._przycisk_pokaz_platnosci)
        pasek_platnosci.addStretch()

        self._etykieta_do_zaplaty_razem = QLabel()
        self._etykieta_po_terminie_razem = QLabel()
        self._etykieta_uzgodnione_w_banku = QLabel()

        formularz_platnosci_podsumowanie = QFormLayout()
        formularz_platnosci_podsumowanie.addRow(
            _etykieta_sumy("Do zapłaty razem:"), self._etykieta_do_zaplaty_razem
        )
        formularz_platnosci_podsumowanie.addRow(
            "Po terminie razem:", self._etykieta_po_terminie_razem
        )
        formularz_platnosci_podsumowanie.addRow(
            "Uzgodnione w banku:", self._etykieta_uzgodnione_w_banku
        )

        self._tabela_platnosci = QTableWidget(0, len(_KOL_PLATNOSCI))
        self._tabela_platnosci.setHorizontalHeaderLabels(list(_KOL_PLATNOSCI))
        self._tabela_platnosci.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_platnosci.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_platnosci.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_platnosci.verticalHeader().setVisible(False)
        self._tabela_platnosci.setMinimumHeight(_wysokosc_tabeli(1))
        # Trzy pozycje płatności (PIT-36L, składka zdrowotna, VAT) i poziomy pasek przewijania, który
        # dokłada się, gdy osiem kolumn nie mieści się w szerokości; bez niego trzeci wiersz jest ucięty.
        self._tabela_platnosci.setMaximumHeight(_wysokosc_tabeli(3) + styl.SZEROKOSC_PASKA_PRZEWIJANIA)
        zastosuj_wyglad_tabeli(self._tabela_platnosci)

        self._etykieta_platnosci_puste = QLabel(_ZDANIE_PLATNOSCI_NIEPOLICZONE)
        self._etykieta_platnosci_puste.setWordWrap(True)

        grupa_platnosci = QGroupBox("Płatności")
        uklad_grupy_platnosci = QVBoxLayout(grupa_platnosci)
        uklad_grupy_platnosci.addLayout(pasek_platnosci)
        uklad_grupy_platnosci.addLayout(formularz_platnosci_podsumowanie)
        uklad_grupy_platnosci.addWidget(self._etykieta_platnosci_puste)
        uklad_grupy_platnosci.addWidget(self._tabela_platnosci)
        uklad.addWidget(grupa_platnosci)

        # --- Składka zdrowotna i ZUS ---
        #
        # Wzorem sekcji „Płatności” wyżej: własne pole miesiąca,
        # własny przycisk, własna tabela — NIE dzieli stanu z „Zaliczka”
        # wyżej, mimo że obie czytają składkę tego samego miesiąca
        # (`uslugi.podatki.dane_skladki_zdrowotnej` reużywa `dane_zaliczki`
        # wewnątrz, ale to szczegół warstwy usług, nie powód, żeby dwie
        # zakładki dzieliły jedno pole na ekranie).
        #
        # Świadomie NIE pokazuje tu drugi raz `wyjasnienie_skladek_
        # spolecznych`/`zastrzezenie_skladka_zdrowotna` — to te same
        # napisy (z `uslugi.podatki.dane_zaliczki` i `deklaracja
        # .ZASTRZEZENIE_SKLADKA_NALEZNA_NIE_ZAPLACONA`), już widoczne wyżej
        # w sekcji „Zaliczka” — drugi egzemplarz tego samego zdania na tym
        # samym ekranie byłby szumem, nie informacją.

        self._pole_miesiac_skladka = QLineEdit(QDate.currentDate().toString("yyyy-MM"))
        self._pole_miesiac_skladka.setToolTip(
            "Miesiąc, za który liczona jest składka zdrowotna (format RRRR-MM)."
        )
        self._przycisk_przelicz_skladke = QPushButton("Przelicz składkę")
        self._przycisk_zapisz_skladke = QPushButton("Drukuj podsumowanie")
        self._przycisk_zapisz_skladke.setEnabled(False)

        pasek_skladka = QHBoxLayout()
        pasek_skladka.addWidget(QLabel("Miesiąc (RRRR-MM):"))
        pasek_skladka.addWidget(self._pole_miesiac_skladka)
        pasek_skladka.addWidget(self._przycisk_przelicz_skladke)
        pasek_skladka.addStretch()
        pasek_skladka.addWidget(self._przycisk_zapisz_skladke)

        self._etykieta_skladka_do_zaplaty = QLabel()
        self._etykieta_skladka_termin = QLabel()
        self._etykieta_skladka_status = QLabel()

        formularz_skladka_kafle = QFormLayout()
        formularz_skladka_kafle.addRow(
            _etykieta_sumy("Składka zdrowotna do zapłaty:"), self._etykieta_skladka_do_zaplaty
        )
        formularz_skladka_kafle.addRow("Termin płatności:", self._etykieta_skladka_termin)
        formularz_skladka_kafle.addRow("Status płatności:", self._etykieta_skladka_status)

        # Karta „Jak obliczono składkę?” — sześć rubryk, przy trzech z nich
        # (`klucz` niepuste) przycisk `Pokaż źródła ›` osadzony w komórce.
        self._tabela_wyliczenie_skladki = QTableWidget(0, len(_KOL_WYLICZENIE_SKLADKI))
        self._tabela_wyliczenie_skladki.setHorizontalHeaderLabels(list(_KOL_WYLICZENIE_SKLADKI))
        zastosuj_wyglad_tabeli(self._tabela_wyliczenie_skladki)
        # Nadpisuje `SingleSelection` z `zastosuj_wyglad_tabeli` wyżej:
        # ta tabela ma przyciski „Pokaż źródła ›” osadzone w komórkach
        # (`setCellWidget`), nie potrzebuje zaznaczenia całego wiersza.
        self._tabela_wyliczenie_skladki.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela_wyliczenie_skladki.verticalHeader().setVisible(False)
        self._tabela_wyliczenie_skladki.setMinimumHeight(_wysokosc_tabeli(1))
        # Najwięcej sześć rubryk: stopa, minimalna składka, miesiąc, dochód, składka należna i (liniowiec) limit odliczenia.
        self._tabela_wyliczenie_skladki.setMaximumHeight(_wysokosc_tabeli(6))
        #: Ostatnie `wyliczenie` z `DaneSkladkiZdrowotnej` — czytane przez
        #: `_pokaz_zrodla_skladki(indeks)` po kliknięciu przycisku w
        #: wierszu (Qt nie niesie danych domenowych w samym przycisku).
        self._wyliczenie_skladki: tuple = ()

        self._etykieta_dra_skladka = QLabel()
        self._etykieta_dra_skladka.setWordWrap(True)

        self._etykieta_wyliczenie_skladki_puste = QLabel()
        self._etykieta_wyliczenie_skladki_puste.setWordWrap(True)

        grupa_wyliczenie_skladki = QGroupBox("Jak obliczono składkę? / DRA")
        uklad_grupy_wyliczenie_skladki = QVBoxLayout(grupa_wyliczenie_skladki)
        uklad_grupy_wyliczenie_skladki.addLayout(pasek_skladka)
        uklad_grupy_wyliczenie_skladki.addLayout(formularz_skladka_kafle)
        uklad_grupy_wyliczenie_skladki.addWidget(self._etykieta_wyliczenie_skladki_puste)
        uklad_grupy_wyliczenie_skladki.addWidget(self._tabela_wyliczenie_skladki)
        uklad_grupy_wyliczenie_skladki.addWidget(self._etykieta_dra_skladka)

        self._etykieta_miesiace_skladki_puste = QLabel()
        self._etykieta_miesiace_skladki_puste.setWordWrap(True)
        self._etykieta_miesiace_skladki_puste.setVisible(False)
        self._tabela_miesiace_skladki = QTableWidget(0, len(_KOL_MIESIACE_SKLADKI))
        self._tabela_miesiace_skladki.setHorizontalHeaderLabels(list(_KOL_MIESIACE_SKLADKI))
        self._tabela_miesiace_skladki.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_miesiace_skladki.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_miesiace_skladki.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_miesiace_skladki.verticalHeader().setVisible(False)
        self._tabela_miesiace_skladki.setMinimumHeight(_wysokosc_tabeli(2))
        self._tabela_miesiace_skladki.setMaximumHeight(_wysokosc_tabeli(4))
        zastosuj_wyglad_tabeli(self._tabela_miesiace_skladki)

        grupa_skladka_zdrowotna = QGroupBox("Składka zdrowotna i ZUS")
        uklad_grupy_skladka_zdrowotna = QVBoxLayout(grupa_skladka_zdrowotna)
        uklad_grupy_skladka_zdrowotna.addWidget(grupa_wyliczenie_skladki)
        uklad_grupy_skladka_zdrowotna.addWidget(QLabel("Składka zdrowotna — miesiąc po miesiącu:"))
        uklad_grupy_skladka_zdrowotna.addWidget(self._etykieta_miesiace_skladki_puste)
        uklad_grupy_skladka_zdrowotna.addWidget(self._tabela_miesiace_skladki)
        uklad.addWidget(grupa_skladka_zdrowotna)
        # --- plik DRA w KEDU 5.7 (panel w osobnym module) ---
        self.panel_dra_kedu = PanelDraKedu(cfg, watek, okres=self._okres_miesiaca)
        uklad.addWidget(self.panel_dra_kedu)
        # --- wspólnik jednoosobowej spółki z o.o.: wpis i wykreślenie w KRS, składka zdrowotna za miesiąc ---
        self.panel_wspolnik = PanelWspolnika(cfg, watek, okres=self._okres_miesiaca)
        uklad.addWidget(self.panel_wspolnik)
        # --- DRA i RCA płatnika z osobami zgłoszonymi, obok DRA właściciela ---
        self.panel_dra_rca = PanelDraRcaPlatnika(cfg, watek, miejsce="podatki", okres=self._okres_miesiaca)
        uklad.addWidget(self.panel_dra_rca)

        # --- PIT-36L roczny ---

        self._selektor_rok_pit36l = QSpinBox()
        self._selektor_rok_pit36l.setRange(dolna_granica_roku(int(self._okres_miesiaca[:4]), self._cfg.data_rozpoczecia.year), 2100)
        self._selektor_rok_pit36l.setValue(int(self._okres_miesiaca[:4]))
        self._przycisk_pit36l = QPushButton("Policz PIT-36L roczny")
        self._przycisk_zapisz_pit36l = QPushButton("Zapisz wydruk (.md)")
        self._przycisk_zapisz_pit36l.setEnabled(False)

        pasek_pit36l = QHBoxLayout()
        pasek_pit36l.addWidget(QLabel("Rok:"))
        pasek_pit36l.addWidget(self._selektor_rok_pit36l)
        pasek_pit36l.addWidget(self._przycisk_pit36l)
        pasek_pit36l.addStretch()
        pasek_pit36l.addWidget(self._przycisk_zapisz_pit36l)

        self._etykieta_przychod_roczny = QLabel()
        self._etykieta_koszty_roczne = QLabel()
        self._etykieta_remanent_poczatkowy = QLabel()
        self._etykieta_remanent_koncowy = QLabel()
        self._etykieta_korekta_remanentowa = QLabel()
        self._etykieta_dochod_roczny = QLabel()
        self._etykieta_skladka_roczna = QLabel()
        self._etykieta_podstawa_przed_strata = QLabel()
        self._etykieta_strata_odliczona = QLabel()
        self._etykieta_podstawa_opodatkowania = QLabel()
        self._etykieta_podatek_nalezny = QLabel()
        self._etykieta_zaliczki_nalezne_rocznie = QLabel()
        self._etykieta_zaliczki_zaplacone_rocznie = QLabel()
        self._etykieta_skladka_roczna_zaplacona = QLabel()
        self._etykieta_kwota_doplata = QLabel()
        self._etykieta_kwota_doplata.setObjectName("podatki_pit36l_kwota_doplata")

        formularz_pit36l = QFormLayout()
        formularz_pit36l.addRow("Przychód roczny:", self._etykieta_przychod_roczny)
        formularz_pit36l.addRow("Koszty roczne:", self._etykieta_koszty_roczne)
        formularz_pit36l.addRow("Remanent początkowy:", self._etykieta_remanent_poczatkowy)
        formularz_pit36l.addRow("Remanent końcowy:", self._etykieta_remanent_koncowy)
        formularz_pit36l.addRow("Korekta remanentowa:", self._etykieta_korekta_remanentowa)
        formularz_pit36l.addRow("Dochód roczny:", self._etykieta_dochod_roczny)
        formularz_pit36l.addRow(
            "Składka zdrowotna należna za miesiące roku kalendarzowego:",
            self._etykieta_skladka_roczna,
        )
        formularz_pit36l.addRow(
            "Składka zdrowotna zapłacona (ewidencja):",
            self._etykieta_skladka_roczna_zaplacona,
        )
        formularz_pit36l.addRow("Podstawa przed odliczeniem straty:", self._etykieta_podstawa_przed_strata)
        formularz_pit36l.addRow("Strata z lat ubiegłych odliczona:", self._etykieta_strata_odliczona)
        formularz_pit36l.addRow("Podstawa opodatkowania:", self._etykieta_podstawa_opodatkowania)
        formularz_pit36l.addRow("Podatek należny roczny:", self._etykieta_podatek_nalezny)
        formularz_pit36l.addRow(
            "Zaliczki należne za rok:", self._etykieta_zaliczki_nalezne_rocznie
        )
        formularz_pit36l.addRow(
            "Zaliczki zapłacone (ewidencja):", self._etykieta_zaliczki_zaplacone_rocznie
        )
        formularz_pit36l.addRow(_etykieta_sumy("Dopłata / zwrot:"), self._etykieta_kwota_doplata)

        # --- Ewidencja wpłat ---
        #
        # Ta sekcja jest źródłem liczb "ZAPŁACONE" wykazanych wyżej.
        # Stoi między zaliczką a zeznaniem rocznym celowo: to jedyne
        # miejsce na tym ekranie, gdzie użytkownik coś WPISUJE, i ma
        # sąsiadować z rubrykami, na które wpisanie wpływa.

        self._wybor_rodzaju_wplaty = QComboBox()
        self._pole_data_wplaty = QLineEdit()
        self._pole_data_wplaty.setPlaceholderText("RRRR-MM-DD (dzień przelewu)")
        self._pole_okres_wplaty = QLineEdit()
        self._pole_okres_wplaty.setPlaceholderText("RRRR-MM (za jaki miesiąc)")
        self._pole_kwota_wplaty = QLineEdit()
        self._pole_kwota_wplaty.setPlaceholderText("np. 432,54")
        self._pole_uwagi_wplaty = QLineEdit()
        self._pole_uwagi_wplaty.setPlaceholderText("uwagi (nieobowiązkowe)")
        # QCheckBox nie zawija tekstu: długi opis w jednym wierszu rozpycha formularz na całą szerokość okna.
        # Pole zostaje krótkie, a zdanie objaśniające idzie pod nim do zawijania.
        self._potwierdzenie_zlozonego_wplaty = QCheckBox("Wpłata jest przed złożeniem zeznania")
        self._potwierdzenie_zlozonego_wplaty.setObjectName("wplata_zlozone_bez_tej_wplaty")
        self._opis_zlozonego_wplaty = QLabel(
            "Wpisuję ją z prawdziwą datą po potwierdzeniu. Tej wpłaty nie da się potem usunąć."
        )
        self._opis_zlozonego_wplaty.setWordWrap(True)
        self._opis_zlozonego_wplaty.setObjectName("wplata_zlozone_opis")
        self._przycisk_zapisz_wplate = QPushButton("Zapisz wpłatę")
        self._przycisk_usun_wplate = QPushButton("Usuń zaznaczoną")
        self._przycisk_na_ryczalt = QPushButton("Zmień na zaliczkę ryczałtu…")
        self._przycisk_odswiez_wplaty = QPushButton("Odśwież")

        formularz_wplaty = QFormLayout()
        formularz_wplaty.addRow("Rodzaj:", self._wybor_rodzaju_wplaty)
        formularz_wplaty.addRow("Data przelewu:", self._pole_data_wplaty)
        formularz_wplaty.addRow("Za okres:", self._pole_okres_wplaty)
        formularz_wplaty.addRow("Kwota:", self._pole_kwota_wplaty)
        formularz_wplaty.addRow("Uwagi:", self._pole_uwagi_wplaty)
        formularz_wplaty.addRow("", self._potwierdzenie_zlozonego_wplaty)
        formularz_wplaty.addRow("", self._opis_zlozonego_wplaty)

        pasek_wplaty = QHBoxLayout()
        pasek_wplaty.addWidget(self._przycisk_zapisz_wplate)
        pasek_wplaty.addWidget(self._przycisk_usun_wplate)
        pasek_wplaty.addWidget(self._przycisk_na_ryczalt)
        pasek_wplaty.addStretch()
        pasek_wplaty.addWidget(self._przycisk_odswiez_wplaty)

        self._tabela_wplat = QTableWidget(0, len(_KOL_WPLATY))
        self._tabela_wplat.setHorizontalHeaderLabels(list(_KOL_WPLATY))
        self._tabela_wplat.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_wplat.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_wplat.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_wplat.verticalHeader().setVisible(False)
        self._tabela_wplat.setMinimumHeight(_wysokosc_tabeli(2))
        self._tabela_wplat.setMaximumHeight(_wysokosc_tabeli(3))
        zastosuj_wyglad_tabeli(self._tabela_wplat)

        # Naprawa (wariant b): jedyna z czterech tabel tego ekranu
        # z PRAWDZIWYM cyklem pusto/pełno — `pobierz_ewidencje_wplat`
        # naprawdę potrafi zwrócić `pozycje=` (rok bez ani jednej
        # zapisanej wpłaty), w odróżnieniu od `_tabela_platnosci`/
        # `_tabela_wyliczenie_skladki` (patrz komentarz w docstringu
        # modułu — te dwie zawsze wracają z danymi, gałąź "wynik pusty"
        # byłaby tam martwym kodem). Tu zasada „pusta tabela ustępuje
        # wyjaśnieniu” ma więc CO robić: pusta ramka + zdanie POD nią idzie
        # w `PustyStan` (wzorzec `ksiegi_dziennik.py:158-162,264-270`).
        self._pusty_stan_wplat = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-dokumenty")
        self._stos_wplat = QStackedWidget()
        self._stos_wplat.addWidget(self._tabela_wplat)
        self._stos_wplat.addWidget(self._pusty_stan_wplat)

        self._etykieta_podsumowanie_wplat = QLabel(_ZDANIE_WPLATY_WCZYTYWANIE)
        self._etykieta_podsumowanie_wplat.setWordWrap(True)
        self._etykieta_podsumowanie_wplat.setObjectName("podatki_podsumowanie_wplat")

        grupa_wplaty = QGroupBox("Ewidencja wpłat — źródło kwot „ZAPŁACONE”")
        uklad_grupy_wplaty = QVBoxLayout(grupa_wplaty)
        uklad_grupy_wplaty.addLayout(formularz_wplaty)
        uklad_grupy_wplaty.addLayout(pasek_wplaty)
        uklad_grupy_wplaty.addWidget(self._stos_wplat)
        uklad_grupy_wplaty.addWidget(self._etykieta_podsumowanie_wplat)
        uklad.addWidget(grupa_wplaty)

        # --- Zwroty nadpłat VAT ---
        # Program nie wykonuje zwrotu: zapisuje to, co urząd zwrócił albo zaliczył (art. 77 § 1 OP).
        # Te same usługi co `podatki wplata zwrot|zwrot-lista|zwrot-usun` i strona.
        self._wybor_rodzaju_zwrotu = QComboBox()
        self._wybor_rodzaju_zwrotu.addItem("JPK_V7M (miesięczna)", "JPK_V7M")
        self._wybor_rodzaju_zwrotu.addItem("JPK_V7K (kwartalna)", "JPK_V7K")
        self._pole_okres_zwrotu = QLineEdit()
        self._pole_okres_zwrotu.setPlaceholderText("RRRR-MM (za jaki miesiąc)")
        self._pole_data_zwrotu = QLineEdit()
        self._pole_data_zwrotu.setPlaceholderText("RRRR-MM-DD (dzień zwrotu albo zaliczenia)")
        self._pole_kwota_zwrotu = QLineEdit()
        self._pole_kwota_zwrotu.setPlaceholderText("np. 500,00")
        self._wybor_sposobu_zwrotu = QComboBox()
        self._wybor_sposobu_zwrotu.addItem("Urząd zwrócił pieniądze", "zwrot")
        self._wybor_sposobu_zwrotu.addItem("Urząd zaliczył na inne zobowiązanie", "zaliczenie")
        self._przycisk_zapisz_zwrot = QPushButton("Odnotuj zwrot")
        self._przycisk_usun_zwrot = QPushButton("Usuń zaznaczony zwrot")

        formularz_zwrotu = QFormLayout()
        formularz_zwrotu.addRow("Rodzaj:", self._wybor_rodzaju_zwrotu)
        formularz_zwrotu.addRow("Za okres:", self._pole_okres_zwrotu)
        formularz_zwrotu.addRow("Data:", self._pole_data_zwrotu)
        formularz_zwrotu.addRow("Kwota:", self._pole_kwota_zwrotu)
        formularz_zwrotu.addRow("Sposób:", self._wybor_sposobu_zwrotu)

        pasek_zwrotu = QHBoxLayout()
        pasek_zwrotu.addWidget(self._przycisk_zapisz_zwrot)
        pasek_zwrotu.addWidget(self._przycisk_usun_zwrot)
        pasek_zwrotu.addStretch()

        self._tabela_zwrotow = QTableWidget(0, len(_KOL_ZWROTOW))
        self._tabela_zwrotow.setHorizontalHeaderLabels(list(_KOL_ZWROTOW))
        self._tabela_zwrotow.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_zwrotow.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_zwrotow.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_zwrotow.verticalHeader().setVisible(False)
        self._tabela_zwrotow.setMaximumHeight(_wysokosc_tabeli(3))
        zastosuj_wyglad_tabeli(self._tabela_zwrotow)

        grupa_zwrotow = QGroupBox("Zwroty nadpłat VAT — co urząd zwrócił albo zaliczył")
        uklad_grupy_zwrotow = QVBoxLayout(grupa_zwrotow)
        uklad_grupy_zwrotow.addLayout(formularz_zwrotu)
        uklad_grupy_zwrotow.addLayout(pasek_zwrotu)
        uklad_grupy_zwrotow.addWidget(self._tabela_zwrotow)
        uklad.addWidget(grupa_zwrotow)

        grupa_pit36l = QGroupBox("PIT-36L roczny")
        uklad_grupy_pit36l = QVBoxLayout(grupa_pit36l)
        uklad_grupy_pit36l.addLayout(pasek_pit36l)
        uklad_grupy_pit36l.addLayout(formularz_pit36l)

        # --- Bramka e-Deklaracji, środowisko TESTOWE ---
        # Te same funkcje co `edeklaracje wyslij|status`; środowisko na
        # sztywno testowe w adapterze. Numer referencyjny dokumentu w toku
        # (i jego plik) pamiętany do „Sprawdź status”; kwoty
        # autoryzującej ekran nie pamięta.
        self._przycisk_edeklaracje_wyslij = QPushButton("Wyślij do bramki testowej e-Deklaracji…")
        self._przycisk_edeklaracje_status = QPushButton("Sprawdź status w bramce testowej")
        self._przycisk_edeklaracje_status.setEnabled(False)
        self._etykieta_edeklaracje = QLabel(NIE_JEST_ZLOZENIEM)
        self._etykieta_edeklaracje.setWordWrap(True)
        self._etykieta_edeklaracje.setObjectName("podatki_edeklaracje_wynik")
        self._edeklaracje_w_toku: tuple[str, Path | PlikZLaptopa, str] | None = None
        self._edeklaracje_plik: tuple[Path | PlikZLaptopa, str] | None = None
        pasek_edeklaracji = QHBoxLayout()
        pasek_edeklaracji.addWidget(self._przycisk_edeklaracje_wyslij)
        pasek_edeklaracji.addWidget(self._przycisk_edeklaracje_status)
        pasek_edeklaracji.addStretch()
        uklad_grupy_pit36l.addLayout(pasek_edeklaracji)
        uklad_grupy_pit36l.addWidget(self._etykieta_edeklaracje)
        self._panel_upo = PanelPlikowSerwera(watek, self, nazwa_rodzaju="UPO")
        self._panel_upo.setObjectName("podatki_upo_serwera")
        uklad_grupy_pit36l.addWidget(self._panel_upo)
        uklad.addWidget(grupa_pit36l)

        # --- Oś progów i terminy do końca roku ---
        # Czwarta sekcja ekranu: cztery progi roku z rejestru reguł i stawek
        # obok dotychczasowego zużycia i prognozy przy równym tempie
        # (`uslugi.os_podatkow.os_podatkow` — ta sama funkcja co CLI
        # `podatki os-progi` i strona), plus terminy podatkowe do 31 grudnia
        # z terminarza programu. Sekcja CZeka na własny przycisk — `odswiez`
        # nie zleca jej niczego (te same powody co „Płatności" wyżej).
        self._pole_rok_os = QLineEdit(str(int(self._okres_miesiaca[:4])))
        self._pole_rok_os.setToolTip("Rok podatkowy osi progów (format RRRR).")
        self._przycisk_os = QPushButton("Pokaż oś")
        pasek_os = QHBoxLayout()
        pasek_os.addWidget(QLabel("Rok (RRRR):"))
        pasek_os.addWidget(self._pole_rok_os)
        pasek_os.addWidget(self._przycisk_os)
        pasek_os.addStretch()

        self._etykieta_os_naglowek = QLabel()
        self._etykieta_os_naglowek.setWordWrap(True)

        self._tabela_os = QTableWidget(0, len(_KOL_OS_PODATKOW))
        self._tabela_os.setHorizontalHeaderLabels(list(_KOL_OS_PODATKOW))
        self._tabela_os.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela_os.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._tabela_os.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._tabela_os.verticalHeader().setVisible(False)
        self._tabela_os.setMinimumHeight(_wysokosc_tabeli(2))
        self._tabela_os.setMaximumHeight(_wysokosc_tabeli(5))
        zastosuj_wyglad_tabeli(self._tabela_os)

        self._etykieta_os_zalozenie = QLabel()
        self._etykieta_os_zalozenie.setWordWrap(True)
        self._etykieta_os_zalozenie.setObjectName("podatki_os_zalozenie")

        self._etykieta_os_terminy = QLabel()
        self._etykieta_os_terminy.setWordWrap(True)
        self._etykieta_os_terminy.setObjectName("podatki_os_terminy")

        grupa_os = QGroupBox("Oś progów i terminy do końca roku")
        uklad_grupy_os = QVBoxLayout(grupa_os)
        uklad_grupy_os.addLayout(pasek_os)
        uklad_grupy_os.addWidget(self._etykieta_os_naglowek)
        uklad_grupy_os.addWidget(self._tabela_os)
        uklad_grupy_os.addWidget(self._etykieta_os_zalozenie)
        uklad_grupy_os.addWidget(self._etykieta_os_terminy)
        uklad.addWidget(grupa_os)
        # --- plik XML zeznania PIT-36L (panel w osobnym module) ---
        self.panel_xml_pit36l = PanelXmlPit36l(cfg, watek, int(self._okres_miesiaca[:4]))
        uklad.addWidget(self.panel_xml_pit36l)
        # --- zeznanie PIT-36 (skala) i jego dane: adres, małżonek (panel w osobnym module) ---
        self.panel_xml_pit36 = PanelXmlPit36(cfg, watek, int(self._okres_miesiaca[:4]))
        uklad.addWidget(self.panel_xml_pit36)
        # --- wysyłka testowa świeżo zapisanego pliku (ten sam dialog co wyżej) ---
        self._plik_xml_do_wyslania: ZeznaniePit36LXml | None = None
        # Stan „wysyłka wolna” trzymany jawnie: `isEnabled` jest fałszem także
        # przy wyłączonym przodku, więc nie nadaje się na źródło prawdy.
        self._wysylka_edeklaracji_wolna = True
        self._przycisk_wyslij_xml = QPushButton("Wyślij ten plik do bramki testowej…")
        self._przycisk_wyslij_xml.setObjectName("pit36l_xml_wyslij_testowo")
        self._przycisk_wyslij_xml.setEnabled(False)
        self.panel_xml_pit36l.dodaj_akcje(self._przycisk_wyslij_xml)
        self.panel_xml_pit36l.plik_gotowy.connect(self._plik_xml_gotowy)
        self.panel_xml_pit36l.plik_uniewazniony.connect(self._plik_xml_uniewazniony)
        self._przycisk_wyslij_xml.clicked.connect(self._wyslij_plik_xml_do_bramki)
        # Wydruki zaliczki, PIT-36L i składki zapisuje serwer u siebie; w trybie
        # zdalnym ten panel pobiera ostatni z nich i otwiera go z katalogu podręcznego.
        self._panel_wydrukow = PanelPlikowSerwera(watek, self, nazwa_rodzaju="wydruk")
        self._panel_wydrukow.setObjectName("podatki_wydruk_serwera")
        uklad.addWidget(self._panel_wydrukow)
        uklad.addStretch()

        self._przycisk_przelicz.clicked.connect(self._przelicz_zaliczke)
        self._przycisk_zapisz_zaliczke.clicked.connect(self._zapisz_wydruk_zaliczki)
        self._przycisk_pit36l.clicked.connect(self._policz_pit36l)
        self._przycisk_zapisz_pit36l.clicked.connect(self._zapisz_wydruk_pit36l)
        self._przycisk_edeklaracje_wyslij.clicked.connect(self._wyslij_edeklaracje_test)
        self._przycisk_edeklaracje_status.clicked.connect(self._sprawdz_status_edeklaracji)
        self._przycisk_zapisz_wplate.clicked.connect(self._zapisz_wplate)
        self._przycisk_usun_wplate.clicked.connect(self._usun_wplate)
        self._przycisk_zapisz_zwrot.clicked.connect(self._zapisz_zwrot)
        self._przycisk_usun_zwrot.clicked.connect(self._usun_zwrot)
        self._przycisk_na_ryczalt.clicked.connect(self._przeklasyfikuj_na_ryczalt)
        self._przycisk_odswiez_wplaty.clicked.connect(self._odswiez_wplaty)
        self._przycisk_pokaz_platnosci.clicked.connect(self._pobierz_platnosci)
        self._przycisk_przelicz_skladke.clicked.connect(self._przelicz_skladke)
        self._przycisk_zapisz_skladke.clicked.connect(self._zapisz_wydruk_skladki)
        self._przycisk_os.clicked.connect(self._pokaz_os_podatkow)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_ZALICZKA, self._blad)
        router.zarejestruj(_POL_ZAPISZ_ZALICZKA, self._blad)
        router.zarejestruj(_POL_PIT36L, self._blad)
        router.zarejestruj(_POL_ZAPISZ_PIT36L, self._blad)
        router.zarejestruj(_POL_WPLATY_LISTA, self._blad)
        router.zarejestruj(_POL_WPLATA_ZAPISZ, self._blad)
        router.zarejestruj(_POL_WPLATA_USUN, self._blad)
        router.zarejestruj(_POL_WPLATA_PRZEKLASYFIKUJ, self._blad)
        router.zarejestruj(_POL_ZWROT_NADPLATY_ZAPISZ, self._blad)
        router.zarejestruj(_POL_ZWROT_NADPLATY_USUN, self._blad)
        router.zarejestruj(_POL_WPLATY_ZWROTOW, self._blad)
        router.zarejestruj(_POL_PLATNOSCI, self._blad)
        router.zarejestruj(_POL_SKLADKA_ZDROWOTNA, self._blad)
        router.zarejestruj(_POL_ZRODLA_REGULY, self._blad)
        router.zarejestruj(_POL_ZAPISZ_SKLADKA, self._blad)
        router.zarejestruj(_POL_EDEKLARACJE_WYSLIJ, self._blad)
        router.zarejestruj(_POL_EDEKLARACJE_STATUS, self._blad)
        router.zarejestruj(_POL_OS_PODATKOW, self._blad)

        self._wyczysc_pola()

    def _wyczysc_zaliczke(self) -> None:
        """Etykiety wyniku zaliczki PIT i składek z `_pokaz_dane_zaliczki`. Wołane przed każdym
        przeliczeniem, więc wynik poprzedniego miesiąca nie zostaje pod polem nowego, także gdy
        program odmówi."""
        for etykieta in (
            self._etykieta_przychod,
            self._etykieta_koszty,
            self._etykieta_dochod,
            self._etykieta_skladka_zdrowotna_miesiac,
            self._etykieta_skladka_zdrowotna_narastajaco,
            self._etykieta_odliczenie,
            self._etykieta_zaliczka_narastajaco,
            self._etykieta_zaliczka_zaplacona,
            self._etykieta_zaliczka_do_zaplaty,
            self._etykieta_mikrorachunek,
            self._etykieta_dra,
            self._etykieta_skladki_spoleczne,
            self._etykieta_zastrzezenie_skladka,
            self._etykieta_zastrzezenie_zaliczki,
        ):
            etykieta.setText("—")

    def _wyczysc_pit36l(self) -> None:
        """Wynik PIT-36L za rok („Policz PIT-36L roczny"). Wołane przed każdym zleceniem, więc wynik
        poprzedniego roku nie zostaje pod polem nowego, także gdy program odmówi."""
        for etykieta in (
            self._etykieta_przychod_roczny,
            self._etykieta_koszty_roczne,
            self._etykieta_remanent_poczatkowy,
            self._etykieta_remanent_koncowy,
            self._etykieta_korekta_remanentowa,
            self._etykieta_dochod_roczny,
            self._etykieta_skladka_roczna,
            self._etykieta_podstawa_przed_strata,
            self._etykieta_strata_odliczona,
            self._etykieta_podstawa_opodatkowania,
            self._etykieta_podatek_nalezny,
            self._etykieta_zaliczki_nalezne_rocznie,
            self._etykieta_zaliczki_zaplacone_rocznie,
            self._etykieta_skladka_roczna_zaplacona,
            self._etykieta_kwota_doplata,
        ):
            etykieta.setText("—")

    def _wyczysc_platnosci(self) -> None:
        """Wynik zakładki „Płatności". Wołane przed każdym pokazaniem zobowiązań, więc zobowiązania
        poprzedniego miesiąca nie zostają pod polem nowego, także gdy program odmówi."""
        self._etykieta_do_zaplaty_razem.setText("—")
        self._etykieta_po_terminie_razem.setText("—")
        self._etykieta_uzgodnione_w_banku.setText("—")
        self._tabela_platnosci.setRowCount(0)
        self._etykieta_platnosci_puste.setText(_ZDANIE_PLATNOSCI_NIEPOLICZONE)

    def _wyczysc_skladke(self) -> None:
        """Wynik składki zdrowotnej: karta z kwotą i terminem, tabela „Jak obliczono" i tabela miesięczna.
        Wołane przed każdym przeliczeniem, więc wynik poprzedniego miesiąca nie zostaje pod polem nowego,
        także gdy program odmówi."""
        for etykieta in (
            self._etykieta_skladka_do_zaplaty,
            self._etykieta_skladka_termin,
            self._etykieta_skladka_status,
        ):
            etykieta.setText("—")
        self._etykieta_dra_skladka.setText("")
        self._tabela_wyliczenie_skladki.setRowCount(0)
        # Stan 3 karty „Jak obliczono składkę?" — ta metoda jest JEDYNYM
        # miejscem, które czyści tę tabelę (z `__init__`, `_podmiot_zmieniony`,
        # `_uniewaznij_wyliczenia` i przed każdym przeliczeniem), więc zdanie
        # stanu pustego należy tutaj, a nie w każdym z wołających osobno.
        self._etykieta_wyliczenie_skladki_puste.setText(_ZDANIE_WYLICZENIE_NIEPOLICZONE)
        self._wyliczenie_skladki = ()
        self._tabela_miesiace_skladki.setRowCount(0)
        self._etykieta_miesiace_skladki_puste.setVisible(False)

    def _wyczysc_pola(self) -> None:
        self._wyczysc_zaliczke()
        self._wyczysc_pit36l()
        self._wyczysc_platnosci()
        self._wyczysc_skladke()
        self._wyczysc_os()
        self._etykieta_os_naglowek.setText(_ZDANIE_OS_NIEPOLICZONE)

    # --- akcje ---

    def _przelicz_zaliczke(self) -> None:
        self._wyczysc_zaliczke()
        miesiac = self._pole_miesiac.text().strip()
        if not miesiac:
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc (RRRR-MM).")
            return
        rok = int(miesiac[:4]) if len(miesiac) >= 4 and miesiac[:4].isdigit() else None
        if rok is not None and not czy_dostepne(rok):
            QMessageBox.warning(
                self,
                "Stawki niedostępne",
                f"Brak zakodowanych stawek podatkowych dla roku {rok} — zaliczka dla tego "
                "roku nie może zostać policzona, dopóki stawki nie zostaną dodane.",
            )
            return
        self._przycisk_przelicz.setEnabled(False)
        self._miesiac_zlecen[_POL_ZALICZKA] = miesiac
        self._kontekst.wyslij(
            self._watek, _POL_ZALICZKA, polecenia.pobierz_dane_zaliczki, miesiac
        )

    def _zapisz_wydruk_zaliczki(self) -> None:
        miesiac = self._pole_miesiac.text().strip()
        if not miesiac:
            return
        self._przycisk_zapisz_zaliczke.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_ZAPISZ_ZALICZKA, polecenia.zapisz_wydruk_zaliczki, miesiac
        )

    def _pobierz_platnosci(self) -> None:
        self._wyczysc_platnosci()
        miesiac = self._pole_miesiac_platnosci.text().strip()
        if not miesiac:
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc (RRRR-MM).")
            return
        self._przycisk_pokaz_platnosci.setEnabled(False)
        self._miesiac_zlecen[_POL_PLATNOSCI] = miesiac
        self._kontekst.wyslij(
            self._watek, _POL_PLATNOSCI, polecenia.pobierz_dane_platnosci, miesiac
        )

    def _przelicz_skladke(self) -> None:
        self._wyczysc_skladke()
        miesiac = self._pole_miesiac_skladka.text().strip()
        if not miesiac:
            QMessageBox.warning(self, "Brak danych", "Podaj miesiąc (RRRR-MM).")
            return
        rok = int(miesiac[:4]) if len(miesiac) >= 4 and miesiac[:4].isdigit() else None
        if rok is not None and not czy_dostepne(rok):
            QMessageBox.warning(
                self,
                "Stawki niedostępne",
                f"Brak zakodowanych stawek podatkowych dla roku {rok} — składka dla tego "
                "roku nie może zostać policzona, dopóki stawki nie zostaną dodane.",
            )
            return
        self._przycisk_przelicz_skladke.setEnabled(False)
        self._miesiac_zlecen[_POL_SKLADKA_ZDROWOTNA] = miesiac
        self._kontekst.wyslij(
            self._watek,
            _POL_SKLADKA_ZDROWOTNA,
            polecenia.pobierz_dane_skladki_zdrowotnej,
            miesiac,
        )

    def _pokaz_zrodla_skladki(self, indeks: int) -> None:
        """Wołane z przycisku `Pokaż źródła ›` osadzonego w wierszu
        `indeks` tabeli wyliczenia — `self._wyliczenie_skladki[indeks]
        .klucz` niesie to, czego `RubrykaWyliczenia` sama nie umie
        odtworzyć w GUI (patrz `gui.polecenia.pobierz_regule_
        obowiazujaca`: klucz pierwszej rubryki zależy od profilu
        podatkowego miesiąca, nie jest stałą)."""
        miesiac = self._pole_miesiac_skladka.text().strip()
        if indeks >= len(self._wyliczenie_skladki) or not miesiac:
            return
        klucz = self._wyliczenie_skladki[indeks].klucz
        if not klucz:
            return
        self._kontekst.wyslij(
            self._watek,
            _POL_ZRODLA_REGULY,
            polecenia.pobierz_regule_obowiazujaca,
            klucz,
            miesiac,
        )

    def _zapisz_wydruk_skladki(self) -> None:
        miesiac = self._pole_miesiac_skladka.text().strip()
        if not miesiac:
            return
        self._przycisk_zapisz_skladke.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_ZAPISZ_SKLADKA, polecenia.zapisz_wydruk_skladki, miesiac
        )

    def _pokaz_os_podatkow(self) -> None:
        """„Pokaż oś” — rok z pola idzie do `polecenia.pobierz_os_podatkow`,
        tej samej funkcji co strona; CLI `podatki os-progi` woła funkcję
        domenową wprost. Roku bez modułu stawek tu NIE blokujemy (w odróżnieniu
        od zaliczki i PIT-36L wyżej): oś czyta progi bezpośrednio z rejestru
        reguł i świadomie pokazuje pozycje „nieznane" zamiast odmawiać całości."""
        rok_tekst = self._pole_rok_os.text().strip()
        if len(rok_tekst) != 4 or not rok_tekst.isdigit():
            QMessageBox.warning(self, "Brak danych", "Podaj rok (RRRR).")
            return
        self._przycisk_os.setEnabled(False)
        self._rok_zlecenia_os = int(rok_tekst)
        self._kontekst.wyslij(self._watek, _POL_OS_PODATKOW, polecenia.pobierz_os_podatkow, int(rok_tekst))

    def _rok_pola_os(self) -> int | None:
        """Rok wpisany w polu osi w chwili odpowiedzi. Pole bez czterech cyfr to `None`: wtedy nic nie zgadza się
        z roku zlecenia i odpowiedź nie wchodzi na ekran."""
        tekst = self._pole_rok_os.text().strip()
        return int(tekst) if len(tekst) == 4 and tekst.isdigit() else None

    def _wyczysc_os(self) -> None:
        """Stan pusty sekcji osi: tabela bez wierszy, nagłówek i założenie
        puste, terminy bez treści. Jedno miejsce wołane z `__init__`
        (przez `_wyczysc_pola`) i z `_podmiot_zmieniony` — przełączenie
        podmiotu nie ma prawa zostawić progów poprzedniego."""
        self._tabela_os.setRowCount(0)
        self._etykieta_os_naglowek.setText("")
        self._etykieta_os_zalozenie.setText("")
        self._etykieta_os_terminy.setText("")

    def _pokaz_dane_os_podatkow(self, dane: DaneOsiPodatkow) -> None:
        """Renderuje wynik `uslugi.os_podatkow.os_podatkow`: kwoty przez
        `formatuj_kwote` (okno formatuje DECYMALE z domeny, nigdy nie liczy),
        pozycje bez liczb przez `powod` zamiast rubryk."""
        self._etykieta_os_naglowek.setText(
            f"Rok {dane.rok} na dzień {dane.na_dzien.isoformat()}: forma "
            f"{dane.forma_opodatkowania}, zamknięte miesiące księgi: "
            f"{dane.miesiace_zamkniete}"
        )
        self._tabela_os.setRowCount(len(dane.pozycje))
        for wiersz, p in enumerate(dane.pozycje):
            if p.uzycie is not None and p.prog is not None:
                uzycie = f"{formatuj_kwote(p.uzycie)} z {formatuj_kwote(p.prog)} zł"
                zapas = (
                    ""
                    if p.zapas_do_progu is None
                    else f"{formatuj_kwote(p.zapas_do_progu)} zł"
                )
                czesci: list[str] = []
                if p.tempo is not None and p.prognoza_konca_roku is not None:
                    czesci.append(
                        f"tempo {formatuj_kwote(p.tempo)} zł/mies.; "
                        f"prognoza końca roku {formatuj_kwote(p.prognoza_konca_roku)} zł"
                    )
                # Miesiąc przekroczenia już jest w opisie — bez powtarzania.
                if p.prognoza_opis is not None:
                    czesci.append(p.prognoza_opis)
                prognoza = "; ".join(czesci)
                powod = p.zastrzezenie or ""
            else:
                uzycie = "—"
                zapas = "—"
                prognoza = "—"
                powod = p.powod or ""
            wartosci = (p.nazwa, p.status, uzycie, zapas, prognoza, powod)
            for kolumna, tekst in enumerate(wartosci):
                element = QTableWidgetItem(tekst)
                if kolumna == 2:
                    element.setToolTip(p.uzycie_opis)
                self._tabela_os.setItem(wiersz, kolumna, element)
        self._etykieta_os_zalozenie.setText(dane.zalozenie_tempa)
        if dane.terminy:
            wiersze_terminow: list[str] = []
            for t in dane.terminy:
                linia = f"{t.data.isoformat()}  {t.opis}"
                if t.data_ustawowa != t.data:
                    linia += f" (ustawowo {t.data_ustawowa.isoformat()})"
                wiersze_terminow.append(linia)
            self._etykieta_os_terminy.setText(
                f"Terminy z terminarza programu do 31.12.{dane.rok}:\n"
                + "\n".join(wiersze_terminow)
            )
        else:
            self._etykieta_os_terminy.setText(
                f"Terminy z terminarza programu do 31.12.{dane.rok}: brak pozycji w terminarzu."
            )

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka okna. Zapisuje go i zaznacza ekran do odświeżenia;
        odczyt robi `odswiez`, który okno woła na widocznym ekranie.

        Zmieniony miesiąc zrzuca tabele płatności i osi, żeby pod nowym miesiącem nie zostały
        kwoty starego. Pola zaliczki i składki już pokazują nowy miesiąc."""
        if okres != self._okres_miesiaca:
            # Wyniki poprzedniego miesiąca nie zostają pod nowym: zaliczka, płatności, składka i oś wracają do pustego stanu,
            # a zapisy wydruku wyłączają się, dopóki nie ma nowego wyniku za nowy miesiąc.
            self._wyczysc_zaliczke()
            self._wyczysc_platnosci()
            self._wyczysc_skladke()
            self._wyczysc_os()
            self._etykieta_os_naglowek.setText(_ZDANIE_OS_NIEPOLICZONE)
            self._przycisk_zapisz_zaliczke.setEnabled(False)
            self._przycisk_zapisz_skladke.setEnabled(False)
        self._okres_miesiaca = okres
        self._pole_miesiac.setText(okres)
        self._pole_miesiac_platnosci.setText(okres)
        self._pole_miesiac_skladka.setText(okres)
        self._pole_rok_os.setText(okres[:4])
        # Selektor PIT-36L i panele XML idą za rokiem nagłówka; zmiana roku zdejmuje ich wynik.
        rok = int(okres[:4])
        if rok != self._selektor_rok_pit36l.value():
            self._selektor_rok_pit36l.setRange(dolna_granica_roku(rok, self._cfg.data_rozpoczecia.year), 2100)
            self._selektor_rok_pit36l.setValue(rok)
            self.panel_xml_pit36l.ustaw_rok(rok)
            self.panel_xml_pit36.ustaw_rok(rok)
        self.panel_dra_kedu.ustaw_okres(okres)
        self.panel_dra_rca.ustaw_okres(okres)
        self.panel_wspolnik.ustaw_okres(okres)

    def odswiez(self) -> None:
        """Ciągnie ewidencję wpłat. Wołane przez `OknoGlowne` po starcie
        wątku bazy — ten sam wzorzec, co `EkranKontrahenci.odswiez` i
        `EkranSrodkiTrwale.odswiez`. Konstruktor widgetu NIE zleca pracy:
        w chwili jego wywołania wątek bazy nie musi jeszcze działać, a
        ekran zbudowany w teście nie ma zlecać niczego sam z siebie.

        Lista rodzajów wpłat też przychodzi tędy, z domeny (`uslugi.podatki
        .dane_ewidencji_wplat`) — kody techniczne mieszkają w
        `podatki.wplaty`, okno ich nie powiela własnym literałem. Próg
        uzasadnienia korekty PIT-36L też dociąga panel tu, nie w konstruktorze."""
        self._odswiez_wplaty()
        self.panel_xml_pit36l.odswiez()
        self.panel_xml_pit36.odswiez()
        # Nieobecności DRA czytają się za miesiąc nagłówka; po zmianie miesiąca tabela musi wrócić.
        self.panel_dra_rca.odswiez()

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści ekran NATYCHMIAST, do stanu
        identycznego z tym zaraz po zbudowaniu widgetu: wyliczenia
        zaliczki i PIT-36L wracają do „—" (`_wyczysc_pola`, ten sam
        stan co przed pierwszym przeliczeniem), przyciski zapisu wydruku
        wyłączają się (tak jak w `__init__`, zanim jest co zapisać), a
        ewidencja wpłat pustoszeje. `OknoGlowne._odswiez_dane` zleca
        odświeżenie ewidencji zaraz potem, ale odpowiedź przyjdzie
        dopiero za chwilę — przez tę chwilę pod nazwą nowego podmiotu
        leżałyby wyliczenia i wpłaty poprzedniego.

        Przyciski akcji odczytowych są tu jawnie WŁĄCZANE, nie tylko dane
        czyszczone — ten sam defekt i ta sama łata, co
        `EkranVatJpk._podmiot_zmieniony` (`tests/
        test_gui_vat_jpk_sygnal_zwrotny.py::
        test_zalegla_odpowiedz_nie_zostawia_martwego_przycisku`): jeżeli
        podmiot przełączy się w trakcie zlecenia w locie (np. `Przelicz
        zaliczkę` wysłane, odpowiedź jeszcze nie wróciła), `_wynik_gotowy`
        odrzuci zaległą odpowiedź PIERWSZĄ instrukcją metody
        (`self._kontekst.przyjmij(id_polecenia)` zwraca `False`) — czyli
        PRZED liniami, które z powrotem włączają przycisk wyłączony na
        czas liczenia. Bez tego przywrócenia tutaj przycisk zostawałby
        martwy na stałe, a użytkownik nie dostawałby żadnego sygnału: ani
        wyniku, ani błędu, ani zmiany stanu."""
        self._wyczysc_pola()
        self._przycisk_zapisz_zaliczke.setEnabled(False)
        self._przycisk_zapisz_pit36l.setEnabled(False)
        self._przycisk_zapisz_skladke.setEnabled(False)
        self._przycisk_przelicz.setEnabled(True)
        self._przycisk_pit36l.setEnabled(True)
        self._przycisk_przelicz_skladke.setEnabled(True)
        self._przycisk_pokaz_platnosci.setEnabled(True)
        self._przycisk_odswiez_wplaty.setEnabled(True)
        self._przycisk_zapisz_wplate.setEnabled(True)
        self._przycisk_usun_wplate.setEnabled(True)
        # Zaległa odpowiedź z tymi przyciskami odrzucana jest zapadką w `_wynik_gotowy`/`_blad`, więc przycisk
        # wraca tylko stąd. Bez tego zostaje wyłączony do restartu programu.
        self._przycisk_na_ryczalt.setEnabled(True)
        self._przycisk_zapisz_zwrot.setEnabled(True)
        self._przycisk_usun_zwrot.setEnabled(True)
        self._przycisk_os.setEnabled(True)
        self._wyczysc_os()
        # Numer referencyjny bramki należy do podmiotu, który go wysłał.
        self._edeklaracje_w_toku = None
        self._edeklaracje_plik = None
        self._wlacz_wysylke_edeklaracji(True)
        self._przycisk_edeklaracje_status.setEnabled(False)
        self._etykieta_edeklaracje.setText(NIE_JEST_ZLOZENIEM)
        self._panel_upo.wyczysc()
        self._panel_wydrukow.wyczysc()
        self._tabela_wplat.setRowCount(0)
        self._stos_wplat.setCurrentWidget(self._tabela_wplat)
        self._tabela_zwrotow.setRowCount(0)
        # Trzy tabele, trzy RÓŻNE przyczyny pustki po przełączeniu
        # podmiotu — i trzy różne zdania.
        # Ewidencja wpłat jedzie kaskadą `OknoGlowne._odswiez_dane` ->
        # `odswiez`, więc jej zdaniem jest „wczytuję"; tabela płatności
        # czeka na własny przycisk, więc jej zdaniem jest „kliknij".
        # Puste `setText("")` w obu miejscach (tak było) czytało się jak
        # „sprawdzone, nic nie ma" o podmiocie, którego program jeszcze
        # nie odczytał — pułapka.
        self._etykieta_podsumowanie_wplat.setText(_ZDANIE_WPLATY_WCZYTYWANIE)
        self._tabela_platnosci.setRowCount(0)
        self._etykieta_platnosci_puste.setText(_ZDANIE_PLATNOSCI_NIEPOLICZONE)

    def _odswiez_wplaty(self) -> None:
        self._przycisk_odswiez_wplaty.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPLATY_LISTA,
            polecenia.pobierz_ewidencje_wplat,
            int(self._okres_miesiaca[:4]),
        )
        self._kontekst.wyslij(self._watek, _POL_WPLATY_ZWROTOW, polecenia.lista_zwrotow_nadplat)

    def _zapisz_zwrot(self) -> None:
        # Pusty rodzaj albo sposób nie jest cichym powrotem: idzie do usługi, która odmawia i mówi, co wybrać.
        rodzaj = self._wybor_rodzaju_zwrotu.currentData()
        sposob = self._wybor_sposobu_zwrotu.currentData()
        self._przycisk_zapisz_zwrot.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZWROT_NADPLATY_ZAPISZ,
            polecenia.zapisz_zwrot_nadplaty,
            rodzaj=rodzaj if rodzaj is not None else "",
            okres=self._pole_okres_zwrotu.text(),
            data_tekst=self._pole_data_zwrotu.text(),
            kwota_tekst=self._pole_kwota_zwrotu.text(),
            sposob=sposob if sposob is not None else "",
            opis=f"Zwrot nadpłaty VAT za {self._pole_okres_zwrotu.text()}",
        )

    def _usun_zwrot(self) -> None:
        wiersz = self._tabela_zwrotow.currentRow()
        if wiersz < 0:
            QMessageBox.warning(self, "Nic nie zaznaczono", "Zaznacz w tabeli zwrot do usunięcia.")
            return
        element = self._tabela_zwrotow.item(wiersz, 0)
        if element is None:
            return
        id_zwrotu = int(element.data(Qt.ItemDataRole.UserRole))
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć zwrot?",
            "Nadpłata wróci o kwotę tego zwrotu, a Skrzynka znowu ją pokaże. Usunąć?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_usun_zwrot.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZWROT_NADPLATY_USUN,
            polecenia.usun_zwrot_nadplaty,
            id_zwrotu=id_zwrotu,
            opis=f"Usunięcie zwrotu nadpłaty (id {id_zwrotu})",
        )

    def _zapisz_wplate(self) -> None:
        # Brak wybranego rodzaju nie jest cichym powrotem: pusty rodzaj idzie do usługi, która odmawia
        # i mówi, co wybrać.
        rodzaj = self._wybor_rodzaju_wplaty.currentData()
        self._przycisk_zapisz_wplate.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPLATA_ZAPISZ,
            polecenia.zapisz_wplate,
            rodzaj if rodzaj is not None else "",
            self._pole_data_wplaty.text(),
            self._pole_okres_wplaty.text(),
            self._pole_kwota_wplaty.text(),
            self._pole_uwagi_wplaty.text(),
            zlozone_bez_tej_wplaty=self._potwierdzenie_zlozonego_wplaty.isChecked(),
            opis=(
                f"Zapis wpłaty: {self._wybor_rodzaju_wplaty.currentText()} "
                f"za okres {self._pole_okres_wplaty.text()}"
            ),
        )

    def _usun_wplate(self) -> None:
        wiersz = self._tabela_wplat.currentRow()
        if wiersz < 0:
            QMessageBox.warning(
                self, "Nic nie zaznaczono", "Zaznacz w tabeli wpłatę do usunięcia."
            )
            return
        element = self._tabela_wplat.item(wiersz, 0)
        if element is None:
            return
        id_wplaty = element.data(Qt.ItemDataRole.UserRole)
        odpowiedz = QMessageBox.question(
            self,
            "Usunąć wpłatę?",
            "Usunięcie wpisu zmieni odliczenie składki zdrowotnej i kwotę "
            "zaliczki do zapłaty. Usunąć?",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_usun_wplate.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPLATA_USUN,
            polecenia.usun_wplate,
            int(id_wplaty),
            opis=f"Usunięcie wpłaty podatku (id {int(id_wplaty)})",
        )

    def _przeklasyfikuj_na_ryczalt(self) -> None:
        wiersz = self._tabela_wplat.currentRow()
        if wiersz < 0:
            QMessageBox.warning(
                self, "Nic nie zaznaczono", "Zaznacz w tabeli wpłatę zaliczki PIT za miesiąc na ryczałcie."
            )
            return
        element = self._tabela_wplat.item(wiersz, 0)
        if element is None:
            return
        id_wplaty = int(element.data(Qt.ItemDataRole.UserRole))
        odpowiedz = QMessageBox.question(
            self,
            "Zmienić rodzaj wpłaty?",
            "Potwierdź, że ta wpłata była zaliczką ryczałtu za ten miesiąc. Program zmieni jej rodzaj na "
            "zaliczkę ryczałtu; kwota, data i przelew zostaną. Jeśli urząd zaksięgował ją na symbol PIT, "
            "wyjaśnij to w urzędzie.",
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._przycisk_na_ryczalt.setEnabled(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_WPLATA_PRZEKLASYFIKUJ,
            polecenia.przeklasyfikuj_zaliczke_na_ryczalt,
            id_wplaty,
            potwierdzono=True,
            opis=f"Zmiana rodzaju wpłaty na zaliczkę ryczałtu (id {id_wplaty})",
        )

    def _policz_pit36l(self) -> None:
        self._wyczysc_pit36l()
        rok = self._selektor_rok_pit36l.value()
        if not czy_dostepne(rok):
            QMessageBox.warning(
                self,
                "Stawki niedostępne",
                f"Brak zakodowanych stawek podatkowych dla roku {rok}.",
            )
            return
        self._przycisk_pit36l.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_PIT36L, polecenia.pobierz_dane_pit36l_roczny, rok
        )

    def _zapisz_wydruk_pit36l(self) -> None:
        rok = self._selektor_rok_pit36l.value()
        self._przycisk_zapisz_pit36l.setEnabled(False)
        self._kontekst.wyslij(
            self._watek, _POL_ZAPISZ_PIT36L, polecenia.zapisz_wydruk_pit36l, rok
        )

    def _wlacz_wysylke_edeklaracji(self, wlaczona: bool) -> None:
        """Oba przyciski wysyłki testowej naraz: przycisk przy pliku XML
        (F-C) jest dodatkowo nieaktywny, dopóki panel nie ma gotowego pliku."""
        self._wysylka_edeklaracji_wolna = wlaczona
        self._przycisk_edeklaracje_wyslij.setEnabled(wlaczona)
        self._przycisk_wyslij_xml.setEnabled(wlaczona and self._plik_xml_do_wyslania is not None)

    def _plik_xml_gotowy(self, wynik: ZeznaniePit36LXml) -> None:
        self._plik_xml_do_wyslania = wynik
        self._wlacz_wysylke_edeklaracji(self._wysylka_edeklaracji_wolna)

    def _plik_xml_uniewazniony(self) -> None:
        self._plik_xml_do_wyslania = None
        self._wlacz_wysylke_edeklaracji(self._wysylka_edeklaracji_wolna)

    def _wyslij_plik_xml_do_bramki(self) -> None:
        plik = self._plik_xml_do_wyslania
        if plik is None:
            return
        self._wyslij_edeklaracje_test_pliku(plik.rok, plik.sciezka, plik.sha256)

    def _wyslij_edeklaracje_test(self) -> None:
        self._wyslij_edeklaracje_test_pliku(self._selektor_rok_pit36l.value(), None)

    def _wyslij_edeklaracje_test_pliku(
        self, rok: int, plik_startowy: Path | None, sha256: str | None = None
    ) -> None:
        """Wspólna ścieżka obu przycisków: ten sam dialog (kwota tylko w
        nim), to samo polecenie i ten sam wynik na ekranie. `plik_startowy`
        wpisuje plik z panelu XML; bez niego użytkownik wybiera go ręcznie.
        `sha256` to skrót pliku z panelu: idzie do polecenia jako
        `oczekiwany_sha256` (plik wygenerowany ponownie poza panelem nie
        zostanie wysłany), ale tylko gdy użytkownik nie zmienił ścieżki."""
        dialog = WysylkaTestowaEDeklaracjiDialog(
            rok_zeznania=rok,
            rok_kwoty=polecenia.rok_kwoty_autoryzujacej_edeklaracji(QDate.currentDate().year()),
            katalog_startowy=self._cfg.sciezka("biezace") / str(rok) / "deklaracje",
            plik_startowy=plik_startowy,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        sciezka, okres = dialog.sciezka_xml(), dialog.okres()
        if sciezka != plik_startowy:
            sha256 = None
        # Zdalnie plik startowy (z panelu XML) leży na serwerze, a każdy inny
        # wskazany w dialogu leży na laptopie i na serwer idzie jako bajty.
        plik: Path | PlikZLaptopa = (
            PlikZLaptopa(sciezka, rok) if self._watek.tryb_zdalny and sciezka != plik_startowy else sciezka
        )
        self._wlacz_wysylke_edeklaracji(False)
        self._przycisk_edeklaracje_status.setEnabled(False)
        # Numer dokumentu w toku zostaje, dopóki nowa wysyłka nie dostanie własnego numeru albo wyniku.
        self._edeklaracje_plik = (plik, okres)
        self._etykieta_edeklaracje.setText(f"Wysyłanie {sciezka.name} do bramki testowej…\n{NIE_JEST_ZLOZENIEM}")
        self._kontekst.wyslij(
            self._watek,
            _POL_EDEKLARACJE_WYSLIJ,
            polecenia.wyslij_zeznanie_testowo_edeklaracje,
            plik,
            kwota_przychodu=dialog.kwota_przychodu(),
            okres=okres,
            sha256=sha256,
            opis=f"okno: wysyłka zeznania {sciezka.name} do bramki testowej e-Deklaracji",
        )
        dialog.wyczysc_kwote()

    def _sprawdz_status_edeklaracji(self) -> None:
        if self._edeklaracje_w_toku is None:
            return
        ref_id, sciezka, okres = self._edeklaracje_w_toku
        self._przycisk_edeklaracje_status.setEnabled(False)
        self._wlacz_wysylke_edeklaracji(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_EDEKLARACJE_STATUS,
            polecenia.sprawdz_status_zeznania_testowo_edeklaracje,
            ref_id,
            sciezka,
            okres=okres,
            opis=(
                "okno: status zeznania "
                f"{(sciezka.sciezka if isinstance(sciezka, PlikZLaptopa) else sciezka).name} "
                "w bramce testowej e-Deklaracji"
            ),
        )

    def _pokaz_wynik_edeklaracji(
        self, wynik: WynikWyslania, dokument: tuple[Path | PlikZLaptopa, str] | None
    ) -> None:
        """`dokument` to plik i okres, których dotyczy wynik: przy wysyłce ostatnio wysłany, przy statusie ten,
        którego numer jest w toku. Wynik w toku zapamiętuje numer razem z tym dokumentem."""
        self._wlacz_wysylke_edeklaracji(True)
        self._etykieta_edeklaracje.setText(opis_wyniku(wynik, tryb_zdalny=self._watek.tryb_zdalny))
        self._panel_upo.ustaw_pliki([wynik.sciezka_upo] if wynik.sciezka_upo else [])
        w_toku = not wynik.przyjete and not wynik.odrzucone
        if w_toku and dokument is not None:
            sciezka, okres = dokument
            self._edeklaracje_w_toku = (wynik.ref_id, sciezka, okres)
        else:
            self._edeklaracje_w_toku = None
        self._przycisk_edeklaracje_status.setEnabled(self._edeklaracje_w_toku is not None)

    # --- wyniki ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        # Zapadka na zaległe odpowiedzi — pierwsza instrukcja metody,
        # przed jakimkolwiek wpisem na ekran (patrz `kontekst_powloki.py`).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        # Zlecenie miesięczne wchodzi na ekran, gdy pole jego miesiąca nadal pokazuje miesiąc, za który poszło (jak w
        # dialogach DRA). Odrzucona odpowiedź odblokowuje przycisk: nowy miesiąc w polu da się policzyć od razu.
        if id_polecenia in _POLECENIA_MIESIECZNE and self._miesiac_zlecen.get(id_polecenia) != self._pole_miesiaca(
            id_polecenia
        ):
            self._odblokuj_miesieczne(id_polecenia)
            return
        # Oś progów zlecona za rok inny niż rok w polu w chwili odpowiedzi nie wchodzi na ekran, ale przycisk wraca do
        # aktywnego: odpowiedź odrzucona to nadal odpowiedź na zlecenie, a bez tego po zmianie roku nie dałoby się
        # policzyć osi ponownie.
        if id_polecenia == _POL_OS_PODATKOW and self._rok_zlecenia_os != self._rok_pola_os():
            self._przycisk_os.setEnabled(True)
            return
        if id_polecenia == _POL_ZALICZKA:
            self._przycisk_przelicz.setEnabled(True)
            self._przycisk_zapisz_zaliczke.setEnabled(True)
            self._pokaz_dane_zaliczki(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPISZ_ZALICZKA:
            self._przycisk_zapisz_zaliczke.setEnabled(True)
            self._panel_wydrukow.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Zapisano", f"Wydruk zaliczki zapisany: {plik}")
        elif id_polecenia == _POL_PIT36L:
            self._przycisk_pit36l.setEnabled(True)
            self._przycisk_zapisz_pit36l.setEnabled(True)
            self._pokaz_dane_pit36l(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_OS_PODATKOW:
            self._przycisk_os.setEnabled(True)
            self._pokaz_dane_os_podatkow(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAPISZ_PIT36L:
            self._przycisk_zapisz_pit36l.setEnabled(True)
            self._panel_wydrukow.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Zapisano", f"Wydruk PIT-36L zapisany: {plik}")
        elif id_polecenia == _POL_WPLATY_LISTA:
            self._przycisk_odswiez_wplaty.setEnabled(True)
            self._pokaz_ewidencje_wplat(wynik)
        elif id_polecenia == _POL_WPLATA_ZAPISZ:
            self._przycisk_zapisz_wplate.setEnabled(True)
            self._pole_kwota_wplaty.clear()
            self._pole_uwagi_wplaty.clear()
            self._potwierdzenie_zlozonego_wplaty.setChecked(False)
            # Kwoty wykazane wyżej właśnie się zdezaktualizowały — mówimy o
            # tym wprost, zamiast zostawiać na ekranie nieaktualną zaliczkę
            # wyglądającą na aktualną.
            self._uniewaznij_wyliczenia()
            self._odswiez_wplaty()
            assert isinstance(wynik, WynikZapisuWplaty)
            if wynik.zdanie:
                # Dopłata z zeznania: tytuł przelewu, którym właściciel ją opłaci.
                QMessageBox.information(self, "Zapisano wpłatę", wynik.zdanie)
        elif id_polecenia == _POL_WPLATA_USUN:
            self._przycisk_usun_wplate.setEnabled(True)
            self._uniewaznij_wyliczenia()
            self._odswiez_wplaty()
            if wynik:
                QMessageBox.information(self, "Usunięcie wpłaty", str(wynik))
        elif id_polecenia == _POL_WPLATA_PRZEKLASYFIKUJ:
            self._przycisk_na_ryczalt.setEnabled(True)
            self._uniewaznij_wyliczenia()
            self._odswiez_wplaty()
            QMessageBox.information(self, "Zmieniono rodzaj wpłaty", str(wynik))
        elif id_polecenia == _POL_ZWROT_NADPLATY_ZAPISZ:
            self._przycisk_zapisz_zwrot.setEnabled(True)
            self._pole_kwota_zwrotu.clear()
            self._odswiez_wplaty()
            QMessageBox.information(self, "Zwrot nadpłaty VAT", str(wynik))
        elif id_polecenia == _POL_ZWROT_NADPLATY_USUN:
            self._przycisk_usun_zwrot.setEnabled(True)
            self._odswiez_wplaty()
            QMessageBox.information(self, "Usunięcie zwrotu", str(wynik))
        elif id_polecenia == _POL_WPLATY_ZWROTOW:
            self._pokaz_zwroty(wynik)
        elif id_polecenia == _POL_PLATNOSCI:
            self._przycisk_pokaz_platnosci.setEnabled(True)
            self._pokaz_dane_platnosci(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_SKLADKA_ZDROWOTNA:
            self._przycisk_przelicz_skladke.setEnabled(True)
            self._przycisk_zapisz_skladke.setEnabled(True)
            self._pokaz_dane_skladki_zdrowotnej(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZRODLA_REGULY:
            self._pokaz_zrodla_regul(wynik)
        elif id_polecenia == _POL_ZAPISZ_SKLADKA:
            self._przycisk_zapisz_skladke.setEnabled(True)
            self._panel_wydrukow.ustaw_pliki([str(wynik)])
            plik = opis_pliku(str(wynik), tryb_zdalny=self._watek.tryb_zdalny)
            QMessageBox.information(self, "Zapisano", f"Podsumowanie składki zapisane: {plik}")
        elif id_polecenia == _POL_EDEKLARACJE_WYSLIJ:
            self._pokaz_wynik_edeklaracji(wynik, self._edeklaracje_plik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_EDEKLARACJE_STATUS:
            # Status odpytuje numer w toku, więc jego plik i okres to te z numeru, a nie z ostatniej wysyłki.
            self._pokaz_wynik_edeklaracji(
                wynik,  # type: ignore[arg-type]
                None if self._edeklaracje_w_toku is None else self._edeklaracje_w_toku[1:],
            )

    def _pole_miesiaca(self, id_polecenia: object) -> str:
        """Miesiąc z pola zlecenia miesięcznego `id_polecenia`, czytany w chwili odpowiedzi."""
        if id_polecenia == _POL_ZALICZKA:
            return self._pole_miesiac.text().strip()
        if id_polecenia == _POL_PLATNOSCI:
            return self._pole_miesiac_platnosci.text().strip()
        return self._pole_miesiac_skladka.text().strip()

    def _odblokuj_miesieczne(self, id_polecenia: object) -> None:
        """Przycisk zlecenia miesięcznego wraca do aktywnego, gdy jego odpowiedź została odrzucona."""
        if id_polecenia == _POL_ZALICZKA:
            self._przycisk_przelicz.setEnabled(True)
        elif id_polecenia == _POL_PLATNOSCI:
            self._przycisk_pokaz_platnosci.setEnabled(True)
        else:
            self._przycisk_przelicz_skladke.setEnabled(True)

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_ZALICZKA:
            self._przycisk_przelicz.setEnabled(True)
        elif id_polecenia == _POL_ZAPISZ_ZALICZKA:
            self._przycisk_zapisz_zaliczke.setEnabled(True)
        elif id_polecenia == _POL_PIT36L:
            self._przycisk_pit36l.setEnabled(True)
        elif id_polecenia == _POL_ZAPISZ_PIT36L:
            self._przycisk_zapisz_pit36l.setEnabled(True)
        elif id_polecenia == _POL_WPLATY_LISTA:
            self._przycisk_odswiez_wplaty.setEnabled(True)
        elif id_polecenia == _POL_WPLATA_ZAPISZ:
            self._przycisk_zapisz_wplate.setEnabled(True)
        elif id_polecenia == _POL_WPLATA_USUN:
            self._przycisk_usun_wplate.setEnabled(True)
        elif id_polecenia == _POL_WPLATA_PRZEKLASYFIKUJ:
            self._przycisk_na_ryczalt.setEnabled(True)
        elif id_polecenia == _POL_ZWROT_NADPLATY_ZAPISZ:
            self._przycisk_zapisz_zwrot.setEnabled(True)
        elif id_polecenia == _POL_ZWROT_NADPLATY_USUN:
            self._przycisk_usun_zwrot.setEnabled(True)
        elif id_polecenia == _POL_PLATNOSCI:
            self._przycisk_pokaz_platnosci.setEnabled(True)
        elif id_polecenia == _POL_SKLADKA_ZDROWOTNA:
            self._przycisk_przelicz_skladke.setEnabled(True)
        elif id_polecenia == _POL_ZRODLA_REGULY:
            # Nic do włączenia z powrotem — przycisk `Pokaż źródła ›` jest
            # w komórce tabeli i nigdy nie jest wyłączany (to czysty,
            # tani odczyt, wołany rzadko, nie ma czego chronić podwójnym
            # kliknięciem). Bez tej gałęzi błąd wpadłby w `else: return`
            # niżej i zniknąłby bez śladu — dokładnie luka znaleziona przy
            # wcześniejszej zmianie.
            pass
        elif id_polecenia == _POL_ZAPISZ_SKLADKA:
            self._przycisk_zapisz_skladke.setEnabled(True)
        elif id_polecenia == _POL_OS_PODATKOW:
            # Każdy błąd osi (zły rok, błąd bazy, odmowa domeny) odblokowuje przycisk i pokazuje okno;
            # oś poprzedniego roku nie zostaje pod nową nazwą.
            self._przycisk_os.setEnabled(True)
            self._wyczysc_os()
        elif id_polecenia in (_POL_EDEKLARACJE_WYSLIJ, _POL_EDEKLARACJE_STATUS):
            # Odmowa przed wysyłką (plik, kwota, dokument) albo błąd bramki:
            # numer referencyjny dokumentu w toku zostaje do ponownego
            # sprawdzenia statusu. Gdy bramka przyjęła dokument, a odpytywanie
            # UPO padło, numer z wyjątku staje się numerem w toku.
            if (
                id_polecenia == _POL_EDEKLARACJE_WYSLIJ
                and isinstance(wyjatek, OdpytywanieUPOError)
                and self._edeklaracje_plik is not None
            ):
                sciezka, okres = self._edeklaracje_plik
                self._edeklaracje_w_toku = (wyjatek.ref_id, sciezka, okres)
            self._wlacz_wysylke_edeklaracji(True)
            self._przycisk_edeklaracje_status.setEnabled(self._edeklaracje_w_toku is not None)
            self._etykieta_edeklaracje.setText(NIE_JEST_ZLOZENIEM)
        else:
            return
        pokaz_blad_domenowy(self, wyjatek)

    def _uniewaznij_wyliczenia(self) -> None:
        """Po zmianie ewidencji wpłat kwoty na ekranie są nieaktualne.

        Zostawienie ich wyglądałoby jak wynik uwzględniający świeżą wpłatę,
        a nim nie jest — a to jest dokładnie ta kwota, którą właściciel
        przepisuje do przelewu. Czyszczenie do „—" jest tu bezpieczniejsze
        niż automatyczne przeliczenie: przeliczenie wymaga miesiąca, którego
        pole może być puste albo dotyczyć innego okresu niż wpisana wpłata.
        Z tego samego powodu czyści się też tabela „Płatności" —
        `dane_platnosci` też liczy „wpłacono" z tej samej ewidencji.

        Wyczyszczona tabela dostaje ZDANIE, nie samą ramkę: „nieaktualne,
        policz ponownie" to co innego niż „policzone, zero zobowiązań",
        a bez tekstu oba wyglądają identycznie (stan 3 musi być
        odróżniony od stanu 2 z zerami)."""
        self._wyczysc_pola()
        self._tabela_platnosci.setRowCount(0)
        self._etykieta_platnosci_puste.setText(_ZDANIE_PLATNOSCI_NIEAKTUALNE)
        # Zeznania XML liczą zaliczki zapłacone i dopłatę z tej samej ewidencji: stary plik i wydruk
        # wyglądałyby na aktualne, a „Wyślij ten plik do bramki testowej” zostałoby włączone.
        self.panel_xml_pit36l.uniewaznij()
        self.panel_xml_pit36.uniewaznij()

    def _pokaz_zwroty(self, zwroty) -> None:
        """Lista zwrotów z usługi. Numer zwrotu siedzi w danych pierwszej kolumny, a kwotę liczy usługa."""
        self._tabela_zwrotow.setRowCount(len(zwroty))
        for wiersz, z in enumerate(zwroty):
            wartosci = (z.okres, z.rodzaj, z.data.isoformat(), z.kwota_tekst, z.sposob)
            for kolumna, wartosc in enumerate(wartosci):
                element = QTableWidgetItem(wartosc)
                if kolumna == 0:
                    element.setData(Qt.ItemDataRole.UserRole, z.id)
                self._tabela_zwrotow.setItem(wiersz, kolumna, element)
        self._tabela_zwrotow.resizeColumnsToContents()

    def _pokaz_ewidencje_wplat(self, dane) -> None:
        # Lista rodzajów zależy od roku (zaliczka ryczałtu tylko w roku na ryczałcie), więc przebudowuje
        # się, gdy zestaw kodów się zmienił. Gdy się nie zmienił, zostaje wybór podatnika.
        kody_wyboru = [kod for kod, _nazwa in dane.rodzaje]
        kody_w_oknie = [
            self._wybor_rodzaju_wplaty.itemData(i) for i in range(self._wybor_rodzaju_wplaty.count())
        ]
        if kody_w_oknie != kody_wyboru:
            self._wybor_rodzaju_wplaty.clear()
            for kod, nazwa in dane.rodzaje:
                self._wybor_rodzaju_wplaty.addItem(nazwa, kod)
            # Bez wyboru domyślnego: pierwszy rodzaj na liście nie jest zaznaczony, więc nie da się go zatwierdzić przez nieuwagę.
            self._wybor_rodzaju_wplaty.setCurrentIndex(-1)

        if not dane.pozycje:
            # Naprawa: rok NAPRAWDĘ bez ani jednej wpłaty (nie
            # „jeszcze nie wiadomo" — ten stan idzie przez `_ZDANIE_WPLATY_
            # WCZYTYWANIE` w `_wyczysc_pola`, osobno). Wyjaśnienie —
            # program liczy odliczenie od zera — jedzie teraz w
            # `PustyStan.opis`, nie POD pustą ramką tabeli; podpis pod
            # stosem wraca do „” tak samo jak przy pełnej tabeli
            # (`test_ekran_zapisuje_wplate...`), żeby nie powtarzać tego
            # samego zdania dwa razy.
            self._tabela_wplat.setRowCount(0)
            self._pusty_stan_wplat.ustaw(
                STAN_INFORMACJA,
                "pusty-dokumenty",
                naglowek="Ewidencja wpłat za ten rok jest pusta",
                opis=(
                    "Program liczy odliczenie składki zdrowotnej od zera i "
                    "wykazuje pełną zaliczkę do zapłaty, dopóki nie zapiszesz "
                    "tu pierwszej wpłaty."
                ),
            )
            self._stos_wplat.setCurrentWidget(self._pusty_stan_wplat)
            self._etykieta_podsumowanie_wplat.setText("")
            return

        self._tabela_wplat.setRowCount(len(dane.pozycje))
        for wiersz, w in enumerate(dane.pozycje):
            wartosci = (w.data_wplaty, w.okres, w.kwota, w.rodzaj_nazwa, w.uwagi, w.okres_obrotowy)
            for kolumna, wartosc in enumerate(wartosci):
                element = QTableWidgetItem(wartosc)
                if kolumna == 0:
                    # Numer wpisu potrzebny do usuwania, ale niepotrzebny
                    # człowiekowi — jedzie w danych wiersza, nie w kolumnie.
                    element.setData(Qt.ItemDataRole.UserRole, w.id)
                self._tabela_wplat.setItem(wiersz, kolumna, element)
        self._tabela_wplat.resizeColumnsToContents()
        self._stos_wplat.setCurrentWidget(self._tabela_wplat)
        self._etykieta_podsumowanie_wplat.setText(dane.podsumowanie)

    def _pokaz_dane_zaliczki(self, dane: DaneZaliczki) -> None:
        w = dane.wynik
        self._etykieta_skladki_spoleczne.setText(dane.skladki_spoleczne_wyjasnienie)
        self._etykieta_zastrzezenie_skladka.setText(dane.zastrzezenie_skladka_zdrowotna)
        self._etykieta_zastrzezenie_zaliczki.setText(dane.zastrzezenie_zaliczki)
        self._etykieta_przychod.setText(f"{formatuj_kwote(w.przychod_narastajaco)} zł")
        self._etykieta_koszty.setText(f"{formatuj_kwote(w.koszty_narastajaco)} zł")
        self._etykieta_dochod.setText(f"{formatuj_kwote(w.dochod_narastajaco)} zł")
        self._etykieta_skladka_zdrowotna_miesiac.setText(f"{formatuj_kwote(w.skladka_zdrowotna)} zł")
        self._etykieta_skladka_zdrowotna_narastajaco.setText(
            f"{formatuj_kwote(w.skladka_zdrowotna_narastajaco)} zł"
        )
        self._etykieta_odliczenie.setText(f"{formatuj_kwote(dane.odliczenie_skladki_zdrowotnej)} zł")
        self._etykieta_zaliczka_narastajaco.setText(f"{formatuj_kwote(w.zaliczka_narastajaco)} zł")
        self._etykieta_zaliczka_zaplacona.setText(f"{formatuj_kwote(w.zaliczki_nalezne_wczesniej)} zł")
        self._etykieta_zaliczka_do_zaplaty.setText(f"<b>{formatuj_kwote(w.zaliczka_biezaca)} zł</b>")
        self._etykieta_mikrorachunek.setText(
            "Wpłata: przelew na mikrorachunek podatkowy (generowany na podatki.gov.pl "
            f"z NIP {dane.mikrorachunek_nip}) — bez żadnej deklaracji (PIT-5/PIT-5L "
            "zniesione w 2007 r.). Jeśli kwota do zapłaty wynosi 0 zł — nie wpłacasz i "
            "nie informujesz urzędu."
        )
        self._etykieta_dra.setText(
            f"Dane do DRA (ePłatnik PUE ZUS): składka zdrowotna za {w.miesiac} to "
            f"{formatuj_kwote(w.skladka_zdrowotna)} zł, liczona od dochodu miesiąca "
            f"poprzedzającego — {w.miesiac_podstawy_skladki}: "
            f"{formatuj_kwote(w.dochod_podstawy_skladki)} zł (art. 81 ust. 2c ustawy o "
            f"świadczeniach opieki zdrowotnej). Kod tytułu ubezpieczenia: "
            f"{dane.kod_tytulu_ubezpieczenia_dra}."
        )

    def _pokaz_dane_pit36l(self, dane: DaneRoczneP36L) -> None:
        self._etykieta_przychod_roczny.setText(f"{formatuj_kwote(dane.przychod_roczny)} zł")
        self._etykieta_koszty_roczne.setText(f"{formatuj_kwote(dane.koszty_roczne)} zł")
        self._etykieta_remanent_poczatkowy.setText(f"{formatuj_kwote(dane.remanent_poczatkowy)} zł")
        self._etykieta_remanent_koncowy.setText(f"{formatuj_kwote(dane.remanent_koncowy)} zł")
        self._etykieta_korekta_remanentowa.setText(f"{formatuj_kwote(dane.korekta_remanentowa)} zł")
        self._etykieta_dochod_roczny.setText(f"{formatuj_kwote(dane.dochod_roczny)} zł")
        self._etykieta_skladka_roczna.setText(f"{formatuj_kwote(dane.skladka_zdrowotna_roczna)} zł")
        self._etykieta_podstawa_przed_strata.setText(f"{formatuj_kwote(dane.podstawa_przed_strata)} zł")
        self._etykieta_strata_odliczona.setText(f"{formatuj_kwote(dane.strata_odliczona)} zł")
        self._etykieta_podstawa_opodatkowania.setText(f"{formatuj_kwote(dane.podstawa_opodatkowania)} zł")
        self._etykieta_podatek_nalezny.setText(f"{formatuj_kwote(dane.podatek_nalezny_roczny)} zł")
        self._etykieta_zaliczki_nalezne_rocznie.setText(
            f"{formatuj_kwote(dane.zaliczki_nalezne_rocznie)} zł"
        )
        self._etykieta_zaliczki_zaplacone_rocznie.setText(
            f"{formatuj_kwote(dane.zaliczki_zaplacone_rocznie)} zł"
        )
        self._etykieta_skladka_roczna_zaplacona.setText(
            f"{formatuj_kwote(dane.skladka_zdrowotna_zaplacona_w_roku)} zł"
        )
        self._etykieta_kwota_doplata.setText(
            f"<b>{dane.kierunek_rozliczenia}: {formatuj_kwote(dane.kwota_rozliczenia)} zł</b>"
        )

    def _pokaz_dane_platnosci(self, dane: DanePlatnosci) -> None:
        self._etykieta_do_zaplaty_razem.setText(dane.do_zaplaty_razem)
        self._etykieta_po_terminie_razem.setText(dane.po_terminie_razem)
        self._etykieta_uzgodnione_w_banku.setText(dane.liczba_uzgodnionych_w_banku)

        # Zdanie stanu 3 znika dopiero po odebraniu wyniku — od tej chwili
        # tabela mówi sama za siebie. `uslugi.podatki.dane_platnosci`
        # zwraca ZAWSZE trzy zobowiązania (PIT-36L, składka, VAT), więc
        # gałęzi „wynik wrócił pusty" tu świadomie nie ma: byłaby martwym
        # kodem udającym pokrycie stanu, którego nic nie potrafi wywołać.
        self._etykieta_platnosci_puste.setText("")
        self._tabela_platnosci.setRowCount(len(dane.zobowiazania))
        for wiersz, z in enumerate(dane.zobowiazania):
            wartosci = (
                z.nazwa,
                z.kwota,
                z.wplacono,
                z.do_zaplaty,
                z.termin_platnosci,
                z.status,
                z.odbiorca,
                z.instrukcja_rachunku,
            )
            for kolumna, wartosc in enumerate(wartosci):
                self._tabela_platnosci.setItem(wiersz, kolumna, QTableWidgetItem(wartosc))
        self._tabela_platnosci.resizeColumnsToContents()

    def _pokaz_dane_skladki_zdrowotnej(self, dane: DaneSkladkiZdrowotnej) -> None:
        self._etykieta_skladka_do_zaplaty.setText(f"<b>{dane.skladka_do_zaplaty}</b>")
        self._etykieta_skladka_termin.setText(dane.termin_platnosci)
        self._etykieta_skladka_status.setText(dane.status_z_flaga)

        # `self._wyliczenie_skladki` zapamiętane TU, przed budową tabeli —
        # `_pokaz_zrodla_skladki(indeks)` czyta je po kliknięciu przycisku
        # w wierszu, Qt nie umie przenieść danych domenowych samym sygnałem.
        self._wyliczenie_skladki = dane.wyliczenie
        # Jak przy tabeli płatności wyżej: zdanie stanu 3 znika po
        # odebraniu wyniku, a gałęzi „wynik wrócił pusty" nie ma, bo
        # `dane_skladki_zdrowotnej` buduje `wyliczenie` ze STAŁEJ krotki
        # rubryk — pusta wraca stamtąd nigdy.
        self._etykieta_wyliczenie_skladki_puste.setText("")
        self._tabela_wyliczenie_skladki.setRowCount(len(dane.wyliczenie))
        for wiersz, rubryka in enumerate(dane.wyliczenie):
            self._tabela_wyliczenie_skladki.setItem(wiersz, 0, QTableWidgetItem(rubryka.etykieta))
            self._tabela_wyliczenie_skladki.setItem(wiersz, 1, QTableWidgetItem(rubryka.wartosc))
            self._tabela_wyliczenie_skladki.setItem(wiersz, 2, QTableWidgetItem(rubryka.zrodlo))
            if rubryka.klucz:
                # `i=wiersz` wiąże numer wiersza W CHWILI TWORZENIA pętli —
                # bez tego wszystkie przyciski dzieliłyby jedną, ostatnią
                # wartość `wiersz` z końca pętli (klasyczna pułapka domknięć
                # w Pythonie przy budowaniu wielu handlerów w jednej pętli).
                przycisk = QPushButton("Pokaż źródła ›")
                przycisk.clicked.connect(
                    lambda _checked=False, i=wiersz: self._pokaz_zrodla_skladki(i)
                )
                self._tabela_wyliczenie_skladki.setCellWidget(wiersz, 3, przycisk)
            else:
                # Wiersz bez `klucz` (np. „Dochód podstawy naliczenia") nie
                # dostaje przycisku — `removeCellWidget`, nie `setCellWidget
                # (..., None)`: PySide6 oczekuje tam `QWidget`, nie `None`.
                self._tabela_wyliczenie_skladki.removeCellWidget(wiersz, 3)
        self._tabela_wyliczenie_skladki.resizeColumnsToContents()

        self._etykieta_dra_skladka.setText(
            f"Dane do DRA (ePłatnik PUE ZUS): okres {dane.dra_okres}, termin złożenia "
            f"{dane.dra_termin_zlozenia}, kod tytułu ubezpieczenia "
            f"{dane.kod_tytulu_ubezpieczenia_dra}."
        )

        # Stan pusty tabeli miesięcznej — jedno z trzech różnych zdań stanu
        # pustego z  (pozostałe dwa: brak stawek, łapane
        # wyżej w `_przelicz_skladke` przez `czy_dostepne`; pusta ewidencja
        # wpłat, już pokazywana przez istniejącą sekcję „Ewidencja wpłat").
        self._tabela_miesiace_skladki.setRowCount(len(dane.miesiace))
        for wiersz, m in enumerate(dane.miesiace):
            wartosci = (
                m.miesiac,
                m.podstawa_wymiaru,
                m.stopa,
                m.skladka_nalezna,
                m.wplacono,
                m.do_zaplaty,
                m.termin_platnosci,
                m.status_z_flaga,
            )
            for kolumna, wartosc in enumerate(wartosci):
                self._tabela_miesiace_skladki.setItem(wiersz, kolumna, QTableWidgetItem(wartosc))
        self._tabela_miesiace_skladki.resizeColumnsToContents()
        self._etykieta_miesiace_skladki_puste.setVisible(not dane.miesiace)
        self._etykieta_miesiace_skladki_puste.setText(
            "Brak miesięcy podlegania składce zdrowotnej w tym roku składkowym."
            if not dane.miesiace
            else ""
        )

    def _pokaz_zrodla_regul(self, reguly) -> None:
        """`reguly` to `tuple[Regula, ...]` z `uslugi.podatki.zrodla_
        reguly` — bez adnotacji typu tutaj celowo: `gui/screens/**` nie
        importuje `podatki.rejestr_regul` (ta sama zasada co dla
        `podatki.stawki_*`, reguła 3 testu architektury, tu stosowana z
        własnej woli, nie z przymusu testu), dokładnie jak `_pokaz_
        ewidencje_wplat` wyżej jest bez adnotacji z tego samego powodu.

        Pokazuje źródło RAZEM z oknem obowiązywania (`Regula.opis_okresu`)
        — samo `zrodlo` bez dat nie odpowiada na pytanie „czy ta reguła
        obowiązywała w tym konkretnym miesiącu, czy to już inna wersja
        przepisu"."""
        if not reguly:
            QMessageBox.information(
                self, "Źródła", "Brak zakodowanej reguły dla tego miesiąca."
            )
            return
        tresc = "\n\n".join(f"{r.zrodlo}\n\nObowiązuje: {r.opis_okresu}" for r in reguly)
        QMessageBox.information(self, "Źródła reguły", tresc)
