"""Ekran „Rozliczenie miesiąca — Zamknięcie" (krok 7 z 7).

Ostatni z ekranów procesu i drugi mutujący po kroku 3
(`kontrola_miesiaca.py`). Wzorzec — powłoka, zapadka na zaległe wyniki,
router błędów per identyfikator polecenia, czyszczenie widoku przy
przełączeniu podmiotu — jest DOKŁADNIE ten sam co w `kontrola_miesiaca
.py`; różni się tylko treść, którą ten ekran pokazuje, i to, że jego
mutacja jest NIEODWRACALNA — w torze KPiR.

## Dwie czynności pod jednym przyciskiem

Krok 7 znaczy co innego dla każdego z dwóch torów księgowych:

* **KPiR** — pieczęć miesiąca z sumą kontrolną i eksportami audytowymi
  (`uslugi.kpir.zamknij_miesiac_i_eksportuj`). NIEODWRACALNA, więc
  potwierdzenie idzie przez `dialogi.OknoPotwierdzenia` (czerwony
  przycisk).
* **księgi rachunkowe** — MIĘKKIE domknięcie ze śladem w dzienniku
  (`uslugi.rozliczenie.domknij_miesiac`). Odwracalne:
  dekret do domkniętego miesiąca nadal wolno dopisać, bo ustawa o
  rachunkowości zna zamknięcie ksiąg za OKRES obrotowy (art. 12 ust. 2),
  nie za miesiąc. Potwierdzenie jest zwykłym pytaniem, bez czerwieni i
  bez słowa „NIEODWRACALNE" — inaczej okno straszyłoby skutkiem, którego
  ta czynność nie ma.

Wyboru dokonuje ADAPTER `gui.polecenia.domknij_miesiac` (jeden z pięciu
nazwanych wyjątków tamtego modułu), a ekran pyta o tor wyłącznie po to,
żeby dobrać napisy — i pyta `PodsumowanieZamkniecia.okres_obrotowy_id`,
czyli dane odczytu, nie `cfg`. Wcześniej przycisk wołał
bezwarunkowo gałąź KPiR-ową: dla spółki włączał się, obiecywał operację
nieodwracalną i kończył odmową usługi, więc krok 7 z siedmiu był w oknie
spółki nieosiągalny.

## Bramka przycisku = dokładnie warunek warstwy usług

`_ustaw_stan_przyciskow` włącza `Zamknij miesiąc` wyłącznie wtedy, gdy
`PodsumowanieZamkniecia.mozna_zamknac` jest prawdą — a to pole jest
przepisane wprost ze `StanRozliczenia.mozna_zamknac`, czyli z TEGO
SAMEGO odczytu, którego pilnuje `uslugi.rozliczenie.waliduj_gotowosc_
miesiaca` wewnątrz `uslugi.kpir.zamknij_miesiac_i_eksportuj`. Okno nie
wynajduje własnego warunku ani nie jest surowsze niż wiersz poleceń.
Przycisk jest wyłączany, NIGDY ukrywany, i zawsze niesie powód — w
`setToolTip` oraz w widocznym zdaniu pod nim, bo dymek nie istnieje dla
kogoś, kto nie trzyma myszy nad przyciskiem.

## Dziewięć stanów ekranu i ich nośniki w tym pliku

1. **Ładowanie** — `_ustaw_zajety(True)` na czas zlecenia: pole okresu i
   oba przyciski wyłączone, poprzednia treść zostaje do chwili odpowiedzi.
2. **Dane** — `_karta_werdyktu` w wariancie zielonym („Wszystkie warunki
   spełnione"), `Zamknij miesiąc` aktywny — bez tego stanu ekran nie
   umiałby pokazać miesiąca gotowego do zamknięcia.
3. **Pusty pierwotny** — `PodsumowanieZamkniecia.pusty`: zdanie „Brak
   wpisów KPiR w {okres} — nie ma czego zamykać.", kwoty zerowe (bo
   wyliczenie z pustej księgi naprawdę daje zera), artefakty
   „Niedostępne". NIE wyłącza przycisku: zamknięcie pustego miesiąca
   jest technicznie możliwe i bywa prawdziwą czynnością.
4. **Pusty po filtrze** — `poza_zakresem_ksiegi`: „Miesiąc poza zakresem
   prowadzonej księgi — zamknięcie nie dotyczy tego okresu."
5. **Błąd odczytu** — `_blad` czyści `self._podsumowanie`, listę
   kontrolną, kwoty i artefakty, po czym wypisuje zdanie o nieznanym
   stanie. Widok sprzed błędu MUSI zniknąć: pusta lista kontrolna bez
   tego zdania czyta się dokładnie jak „nic nie blokuje", czyli
   twierdzenie ODWROTNE od prawdy.
6. **Usługa zewnętrzna niedostępna** — wiersz „Wysyłki" listy kontrolnej
   miałby pokazać warunek NIEPOTWIERDZONY, nie niespełniony.
   `_STATUS_NIEPOTWIERDZONY` i `_powod_wiersza` są tu gotowe, ale
   **dziś nie mają czego pokazać** — patrz `LUKA:` niżej.
7. **Blokada regulaminowa** — główny stan ekranu: czerwona karta z
   `powod_odmowy`, przycisk wyłączony, lista kontrolna wskazuje kroki.
8. **Okres zamknięty** — `zamkniety`: karta „{Miesiąc} zamknięty
   {data}", przycisk wyłączony z powodem „Miesiąc jest już zamknięty."
   odmowa `kpir.miesiac_juz_zamkniety` NIE ma prawa dojść do użytkownika jako
   wyjątek — ekran wie o tym z `mozna_zamknac`, zanim ktokolwiek
   kliknie.
9. **Brak reguły** — `ostrzezenie_regul`: pas ostrzegawczy, kwoty „—"
   (nigdy zera), a przycisk zostaje AKTYWNY. Zamknięcie miesiąca jest
   czynnością księgową, nie podatkową.

LUKA: stanu 6 program dziś nie umie wyprodukować. `uslugi.rozliczenie
.Status` zawiera wartość `"Nieznane"` i `StanRozliczenia` ma pole
`niedostepne_sprawdzenia` — ale `stan_miesiaca` NIE PRZYPISUJE tego
statusu żadnemu krokowi i zwraca `niedostepne_sprawdzenia=` zawsze
(zmierzone grepem po całym `src/eliczydlo/`: jedyne wystąpienia
`"Nieznane"` to definicja typu i komentarze). Krok „Wysyłki" dostaje
dziś wyłącznie „Zakończone" / „Wymaga uwagi" / „Zablokowane". Ekran jest
na ten status przygotowany i pokaże go w chwili, gdy warstwa usług
zacznie go zwracać; udawanie, że pokrycie już jest, byłoby gorsze niż
nazwanie luki.

## Czego ten ekran NIE robi

- **nie zamyka roku** — to `uslugi.kpir.zamknij_rok_i_eksportuj`, osobny
  ekran (`gui/screens/zamkniecia.py`), wymaga obu remanentów;
- **nie otwiera miesiąca z powrotem** — takiej funkcji nie ma w
  programie w żadnej postaci;
- **nie robi kopii zapasowej** i nie pokazuje jej stanu — historii
  backupów schemat nie trzyma (patrz `uslugi.rozliczenie
  .podsumowanie_zamkniecia`, akapit `BRAK W PROGRAMIE:`);
- **nie wysyła niczego** — to krok 5;
- **nie pokazuje historii zamknięć innych miesięcy** — to zakładka
  Księgowość > Zamknięcia;
- **nie uwierzytelnia użytkownika** — modułu uwierzytelniania w
  programie nie ma, więc nie ma też „Windows Hello".

DECYZJA PROJEKTOWA: co robi użytkownik po OMYŁKOWYM zamknięciu
miesiąca? Ogon odmowy zamknięcia (`rozliczenie.miesiac_niegotowy`)
mówi, że wyjściem jest storno — ale ścieżki storna
program nie ma w żadnej postaci: nie ma polecenia CLI, nie ma funkcji w
`uslugi/`, nie ma kolumny w schemacie. Dialog potwierdzenia mówi więc
wprost, że cofnięcie nie jest przewidziane, i to jest dziś cała
odpowiedź. Otwarte pytanie: czy program ma dostać ścieżkę
storna (wpis odwrotny w kolejnym otwartym miesiącu, z odesłaniem do
zamkniętego), czy zostaje przy „zamknięcie jest ostateczne, poprawka
idzie przez księgowego"?"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.dialogi import OknoPotwierdzenia, PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.screens.zamkniecia import ZamknijMimoOstrzezenDialog
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.rozliczenie import Artefakt, PodsumowanieZamkniecia, StanKroku

_POL_PODSUMOWANIE = "zamkniecie_krok7_podsumowanie"
_POL_ZAMKNIJ = "zamkniecie_krok7_zamknij"

_KOLUMNY_LISTY = ("Nr", "Krok", "Status", "Powód")
_KOLUMNY_KWOT = ("Pozycja", "Kwota")
_KOLUMNY_ARTEFAKTOW = ("Artefakt", "Format", "Stan", "Ścieżka")

#: Status kroku, który znaczy „program nie potwierdził", a nie „program
#: sprawdził i wyszło źle" (stan 6). Wartość pochodzi z
#: `uslugi.rozliczenie.Status`; dziś `stan_miesiaca` jej nie zwraca —
#: patrz `LUKA:` w docstringu modułu.
_STATUS_NIEPOTWIERDZONY = "Nieznane"

#: Zdanie odróżniające warunek NIEPOTWIERDZONY od NIESPEŁNIONEGO.
#: Stan 6: zdanie musi rozróżniać te dwie rzeczy.
_POWOD_NIEPOTWIERDZONY = (
    "Warunek NIEPOTWIERDZONY (nie: niespełniony) — sprawdzenie nie doszło "
    "do skutku, więc program nie wie, czy krok jest w porządku."
)

_POWOD_BLAD_ODCZYTU = "Nie udało się odczytać stanu rozliczenia"

_NAZWY_MIESIECY = (
    "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
    "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
)


def _etykieta_naglowek_sekcji(tekst: str) -> QLabel:
    """Nagłówek podsekcji wewnątrz karty — pogrubiony przez `QFont.
    setBold`, NIE przez `<b>...</b>` (naprawa): ten sam powód co
    `podatki._etykieta_sumy` — pogrubienie znacznikiem HTML w zwykłym
    `QLabel` jest jedynym takim wystąpieniem w `screens/`, reszta
    programu pogrubia etykiety przez `QFont`, nie przez markup."""
    etykieta = QLabel(tekst)
    czcionka = etykieta.font()
    czcionka.setBold(True)
    etykieta.setFont(czcionka)
    return etykieta


def _nazwa_miesiaca(okres: str) -> str:
    """„Sierpień 2026" z „2026-08"; sam `okres`, gdy nie da się rozebrać
    (pole jest wpisywane ręcznie, więc może być czymkolwiek)."""
    try:
        rok = int(okres[:4])
        miesiac = int(okres[5:7])
    except (ValueError, IndexError):
        return okres
    if not 1 <= miesiac <= 12:
        return okres
    return f"{_NAZWY_MIESIECY[miesiac - 1]} {rok}"


class _PotwierdzZamkniecieKroku7Dialog(OknoPotwierdzenia):
    """Potwierdzenie OBOWIĄZKOWE przed mutacją: zamknięcie jest
    nieodwracalne i blokuje edycję wpisów miesiąca, więc dialog podaje
    okres, sumę kontrolną i to, że cofnięcie nie jest przewidziane.

    Cienka podklasa `dialogi.OknoPotwierdzenia` — JEDYNEGO miejsca
    czerwonego przycisku w programie (operacja nieodwracalna ma własne,
    czerwone potwierdzenie).
    Nazwa klasy zostaje ta sama, którą testy monkeypatchują wprost
    (`modul_ekranu._PotwierdzZamkniecieKroku7Dialog.exec`) — to jest
    podklasa `QDialog`, więc `.exec` pozostaje dokładnie tak samo
    podmienialne, jak było w oryginalnej, samodzielnej klasie.

    ## Suma kontrolna, której jeszcze nie ma

    Dialog ma podać sumę kontrolną, ale PRZED zamknięciem
    program jej nie zna — `kpir.zamkniecie.zamknij_miesiac` liczy
    `przychod=…;koszty=…` dopiero w transakcji pieczęci i dopiero wtedy
    zapisuje do `zamkniecie_miesiaca.suma_kontrolna_kpir`. Tekst mówi
    więc wprost, że suma powstanie PRZY ZAPISIE i że będzie widoczna po
    zamknięciu — zamiast pokazywać liczbę policzoną tu, na boku, która
    mogłaby się od zapisanej różnić, gdyby między dialogiem a kliknięciem
    ktoś dopisał wpis. Wartość zmyślona w polu opisanym „suma kontrolna"
    jest gorsza niż jawnie zapowiedziany brak."""

    def __init__(self, okres: str, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Zamknij miesiąc {okres}",
            f"Zamknięcie miesiąca {okres} ({_nazwa_miesiaca(okres)}) jest NIEODWRACALNE.",
            (
                "Pieczętuje treść księgi tego miesiąca i blokuje dalszą edycję "
                "jego wpisów. Cofnięcie zamknięcia nie jest przewidziane — "
                "program nie ma funkcji otwierającej miesiąc z powrotem; "
                "poprawka po zamknięciu wymaga storna, nie edycji wpisu. Suma "
                "kontrolna powstanie dopiero przy zapisie i będzie widoczna na "
                "tym ekranie po zamknięciu. Program nie zna jej przed operacją "
                "i nie pokazuje tu wartości zastępczej."
            ),
            "Zamknij miesiąc",
        )


class EkranZamkniecieKrok7(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._podsumowanie: PodsumowanieZamkniecia | None = None
        #: Powód, dla którego przycisk jest wyłączony, gdy nie ma
        #: podsumowania. Stan 5 podstawia tu własne zdanie, żeby wyłączony
        #: przycisk nie wyglądał jak „jeszcze nic nie wczytano".
        self._powod_bez_danych = "Najpierw pokaż podsumowanie wybranego okresu."

        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Zamknięcie (krok 7 z 7)")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        # Stan 9 — pas ostrzegawczy nad wszystkim, widoczny tylko wtedy,
        # gdy usługa zwróci `ostrzezenie_regul`.
        self._pas_regul = QLabel()
        self._pas_regul.setWordWrap(True)
        self._pas_regul.setVisible(False)

        # --- lewa kolumna: lista kontrolna ---
        self._tabela_listy = QTableWidget(0, len(_KOLUMNY_LISTY))
        self._tabela_listy.setHorizontalHeaderLabels(_KOLUMNY_LISTY)
        self._tabela_listy.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_listy.verticalHeader().setVisible(False)
        # Naprawa: `zastosuj_wyglad_tabeli` ustawia WSZYSTKIE
        # kolumny na `Interactive` i `SelectionMode` na `SingleSelection`
        # (`powloka.py`) — wołane PO trybach per kolumna/`NoSelection`
        # niżej kasowałoby oba z powrotem. Wzorzec `ksiegi_dziennik.py
        # :148-153`: najpierw wygląd, potem nadpisania, które MAJĄ wygrać.
        zastosuj_wyglad_tabeli(self._tabela_listy)
        # Ta tabela jest do czytania, nie do zaznaczania — nadpisuje
        # `SingleSelection` z `zastosuj_wyglad_tabeli` wyżej, musi więc
        # być PO niej.
        self._tabela_listy.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_listy = self._tabela_listy.horizontalHeader()
        naglowek_listy.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_listy.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_listy.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_listy.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        lewa = Karta("Lista kontrolna zamknięcia miesiąca")
        lewa.dodaj(self._tabela_listy, 1)

        # --- środkowa kolumna: kwoty, artefakty, suma kontrolna ---
        self._tabela_kwot = QTableWidget(0, len(_KOLUMNY_KWOT))
        self._tabela_kwot.setHorizontalHeaderLabels(_KOLUMNY_KWOT)
        self._tabela_kwot.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_kwot.verticalHeader().setVisible(False)
        # Naprawa: patrz identyczny komentarz przy `_tabela_listy`
        # wyżej — kolejność ma znaczenie, oba nadpisania (tryb kolumny,
        # `NoSelection`) muszą iść PO `zastosuj_wyglad_tabeli`.
        zastosuj_wyglad_tabeli(self._tabela_kwot)
        self._tabela_kwot.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self._tabela_kwot.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )

        self._tabela_artefaktow = QTableWidget(0, len(_KOLUMNY_ARTEFAKTOW))
        self._tabela_artefaktow.setHorizontalHeaderLabels(_KOLUMNY_ARTEFAKTOW)
        self._tabela_artefaktow.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_artefaktow.verticalHeader().setVisible(False)
        # Naprawa: patrz identyczny komentarz przy `_tabela_listy`
        # wyżej — kolejność ma znaczenie, oba nadpisania (tryb kolumny,
        # `NoSelection`) muszą iść PO `zastosuj_wyglad_tabeli`.
        zastosuj_wyglad_tabeli(self._tabela_artefaktow)
        self._tabela_artefaktow.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        naglowek_artefaktow = self._tabela_artefaktow.horizontalHeader()
        naglowek_artefaktow.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        self._suma_kontrolna = QLabel()
        self._suma_kontrolna.setWordWrap(True)
        # Osobnego przycisku „kopiuj” przy sumie kontrolnej nie ma —
        # zaznaczalny tekst robi to samo bez dokładania widżetu.
        self._suma_kontrolna.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        srodek = Karta("Podsumowanie zamknięcia")
        srodek.dodaj(self._tabela_kwot)
        srodek.dodaj(_etykieta_naglowek_sekcji("Wygenerowane artefakty"))
        srodek.dodaj(self._tabela_artefaktow)
        # Artefakty leżą na serwerze (tryb zdalny): pobranie do katalogu podręcznego i otwarcie.
        self._panel_artefaktow = PanelPlikowSerwera(watek, self, nazwa_rodzaju="artefakt zamknięcia")
        self._panel_artefaktow.setObjectName("zamkniecie_krok7_artefakty_serwera")
        srodek.dodaj(self._panel_artefaktow)
        srodek.dodaj(_etykieta_naglowek_sekcji("Suma kontrolna"))
        srodek.dodaj(self._suma_kontrolna)

        # --- prawa kolumna: werdykt i przycisk ---
        self._karta_werdyktu = QLabel()
        self._karta_werdyktu.setWordWrap(True)

        self._zdanie_stanu = QLabel()
        self._zdanie_stanu.setWordWrap(True)

        # Przycisk NIGDY nie znika, a powód jego wyłączenia musi
        # być WIDOCZNY, nie tylko w dymku.
        self._powod_przycisku = QLabel()
        self._powod_przycisku.setWordWrap(True)

        self._przycisk_zamknij = QPushButton("Zamknij miesiąc")
        # Naprawa: jedyna główna akcja tego ekranu — wzorzec
        # `kreator_faktury.py:_przycisk_wystaw`. Nie jest to przycisk
        # `rola="nieodwracalny"` (czerwony): tę rolę ma WYŁĄCZNIE OK w
        # `_PotwierdzZamkniecieKroku7Dialog` (`dialogi.OknoPotwierdzenia`)
        # — jedyny mechanizm czerwonego przycisku w programie.
        self._przycisk_zamknij.setProperty("rola", "glowny")
        self._przycisk_zamknij.setEnabled(False)
        self._przycisk_zamknij.clicked.connect(self._zamknij_miesiac)
        # Furtka tylko na blokady obchodzalne, z uzasadnieniem (wzorem ekranu KPiR).
        self._przycisk_mimo_ostrzezen = QPushButton("Domknij mimo ostrzeżeń…")
        self._przycisk_mimo_ostrzezen.setVisible(False)
        self._przycisk_mimo_ostrzezen.clicked.connect(self._zamknij_miesiac_mimo_ostrzezen)

        prawa = Karta("Podsumowanie kroku")
        prawa.dodaj(self._karta_werdyktu)
        prawa.dodaj(self._zdanie_stanu)
        prawa.dodaj(self._przycisk_zamknij)
        prawa.dodaj(self._przycisk_mimo_ostrzezen)
        prawa.dodaj(self._powod_przycisku)
        prawa.uklad.addStretch(1)

        kolumny = QHBoxLayout()
        kolumny.addWidget(lewa, 3)
        kolumny.addWidget(srodek, 3)
        kolumny.addWidget(prawa, 2)

        # Karta „Zamknięcie" — trzy
        # kolumny wyżej wchodzą do niej jako jedna grupa, żeby stan pusty
        # pierwotny (`self._pusty_stan`) mógł je zastąpić w całości.
        self._karta_zamkniecie = QWidget()
        uklad_karty_zamkniecie = QVBoxLayout(self._karta_zamkniecie)
        uklad_karty_zamkniecie.setContentsMargins(0, 0, 0, 0)
        uklad_karty_zamkniecie.addLayout(kolumny)

        # Stan 3 (pusty pierwotny): zanim właściciel wpisze okres i
        # naciśnie „Pokaż" ani razu, ekran wyjaśnia, co pokaże, zamiast
        # trzech pustych kolumn.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Zamknięcie”.",
            "To nie są puste kolumny. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć warunki domknięcia miesiąca i "
            "listę kontrolną.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pas_regul)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_zamkniecie, 1)

        # Zasłona zajętości — patrz uzasadnienie w
        # `kontrola_miesiaca.py`, ten sam wzorzec. Ta operacja jest
        # NIEODWRACALNA, więc pytanie „czy to już się zapisało?" pod
        # zasłoną ma tu szczególną wagę.
        self._zajetosc = NakladkaZajetosci(self)
        #: Miesiąc z nagłówka wpisany, gdy ekran był ukryty; czyta się go przy wejściu.
        self._okres_do_odczytu = False

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_PODSUMOWANIE, self._blad)
        router.zarejestruj(_POL_ZAMKNIJ, self._blad)

        self._ustaw_stan_przyciskow()

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_zamkniecie.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def ustaw_okres(self, okres: str) -> None:
        """Miesiąc z nagłówka programu. Widoczny ekran czyta podsumowanie od razu, ukryty przy wejściu."""
        self._pole_okres.setText(okres)
        if self.isVisible():
            self._pokaz()
        else:
            self._okres_do_odczytu = True

    def showEvent(self, zdarzenie) -> None:  # noqa: N802, nazwa Qt
        super().showEvent(zdarzenie)
        if self._okres_do_odczytu:
            self._okres_do_odczytu = False
            self._pokaz()

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._okres_do_odczytu = False
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_PODSUMOWANIE,
            polecenia.pobierz_podsumowanie_zamkniecia,
            okres,
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        """Przełączenie podmiotu czyści widok NATYCHMIAST — wzorzec z pozostałych ekranów,
        patrz `kontrola_miesiaca.py`/`zamkniecia.py`. Podsumowanie
        zamknięcia jednego podmiotu pokazane przy nazwie drugiego byłoby
        tu szczególnie kosztowne: na jego podstawie klika się operację
        nieodwracalną."""
        self._podsumowanie = None
        self._powod_bez_danych = "Najpierw pokaż podsumowanie wybranego okresu."
        self._wyczysc_widok()
        # Naprawa: odpowiedź w locie po zmianie podmiotu ginie w
        # `PowlokaEkranu` (rewizja się zmieniła, `_wynik_gotowy` ją
        # odrzuca) — nic już nie zdejmie zasłony za nas, trzeba tu.
        self._ustaw_zajety(False)
        self._pokazano_wyniki(False)
        self._ustaw_stan_przyciskow()

    def _wyczysc_widok(self) -> None:
        self._tabela_listy.setRowCount(0)
        self._tabela_kwot.setRowCount(0)
        self._tabela_artefaktow.setRowCount(0)
        self._panel_artefaktow.wyczysc()
        self._suma_kontrolna.setText("")
        self._karta_werdyktu.setText("")
        self._zdanie_stanu.setText("")
        self._pas_regul.setText("")
        self._pas_regul.setVisible(False)

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_PODSUMOWANIE:
            self._ustaw_zajety(False)
            self._pokaz_podsumowanie(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_ZAMKNIJ:
            self._ustaw_zajety(False)
            self._po_domknieciu(wynik)  # type: ignore[arg-type]

    def _po_domknieciu(self, wynik: polecenia.WynikDomknieciaMiesiaca) -> None:
        """Tytuł i treść przychodzą Z ADAPTERA, gotowe.

        Pieczęć miesiąca KPiR i miękkie domknięcie miesiąca spółki to
        dwie różne czynności; ekran nie ma prawa opisywać jednej zdaniem
        o drugiej ani pytać o formę prawną, żeby to zdanie wybrać
        (reguła 4)."""
        QMessageBox.information(
            self,
            "Miesiąc zamknięty" if wynik.nieodwracalne else "Miesiąc domknięty",
            wynik.komunikat,
        )
        # Samoodświeżenie: po pieczęci ekran MUSI pokazać nowy stan —
        # sumę kontrolną, znacznik czasu i wyłączony przycisk z
        # powodem „Miesiąc jest już zamknięty." (stan 8). Wzorzec:
        # `kontrola_miesiaca._wynik_gotowy`.
        self._pokaz()

    @staticmethod
    def _powod_wiersza(krok: StanKroku) -> str:
        """Kolumna „Powód" listy kontrolnej.

        Stan 6: krok o statusie `Nieznane` dostaje zdanie mówiące, że
        warunek jest NIEPOTWIERDZONY, a nie niespełniony — bo to są dwie
        różne rzeczy i tylko druga jest zarzutem wobec księgi. Dziś ta
        gałąź jest nieosiągalna (patrz `LUKA:` w docstringu modułu) i
        zostaje wpisana świadomie, jako miejsce gotowe na status, który
        `stan_miesiaca` zacznie kiedyś zwracać."""
        if krok.status == _STATUS_NIEPOTWIERDZONY:
            return _POWOD_NIEPOTWIERDZONY
        return krok.powod_blokady

    def _pokaz_podsumowanie(self, podsumowanie: PodsumowanieZamkniecia) -> None:
        self._podsumowanie = podsumowanie
        self._powod_bez_danych = "Najpierw pokaż podsumowanie wybranego okresu."

        # Napis przycisku z DANYCH odczytu, nie z `cfg` i nie z napisu:
        # w torze ksiąg rachunkowych miesiąca się nie „zamyka" — domyka
        # się go miękko, a pieczęć obejmuje okres
        # obrotowy. `okres_obrotowy_id` jest wypełniony dokładnie dla
        # tego toru.
        self._przycisk_zamknij.setText(
            "Zamknij miesiąc"
            if podsumowanie.okres_obrotowy_id is None
            else "Domknij miesiąc"
        )
        # Furtka nazywa się jak zwykłe zamknięcie tego toru: w KPiR to pieczęć, więc „Zamknij”.
        self._przycisk_mimo_ostrzezen.setText(
            "Zamknij mimo ostrzeżeń…"
            if podsumowanie.okres_obrotowy_id is None
            else "Domknij mimo ostrzeżeń…"
        )

        # Lista kontrolna (siedem wierszy, te same co pasek chevronów).
        self._tabela_listy.setRowCount(len(podsumowanie.lista_kontrolna))
        for wiersz, krok in enumerate(podsumowanie.lista_kontrolna):
            self._tabela_listy.setItem(wiersz, 0, QTableWidgetItem(str(krok.numer)))
            self._tabela_listy.setItem(wiersz, 1, QTableWidgetItem(krok.nazwa))
            self._tabela_listy.setItem(wiersz, 2, QTableWidgetItem(krok.status))
            self._tabela_listy.setItem(
                wiersz, 3, QTableWidgetItem(self._powod_wiersza(krok))
            )

        # Kwoty + wiersz „Razem". Kwoty przychodzą GOTOWYMI NAPISAMI z
        # warstwy usług — `gui/**` nie importuje `decimal` i niczego tu
        # nie sumuje (reguła 3 testu architektury).
        self._tabela_kwot.setRowCount(len(podsumowanie.kwoty) + 1)
        for wiersz, (nazwa, kwota) in enumerate(podsumowanie.kwoty):
            self._tabela_kwot.setItem(wiersz, 0, QTableWidgetItem(nazwa))
            self._tabela_kwot.setItem(wiersz, 1, QTableWidgetItem(kwota))
        ostatni = len(podsumowanie.kwoty)
        self._tabela_kwot.setItem(ostatni, 0, QTableWidgetItem("Razem"))
        self._tabela_kwot.setItem(
            ostatni, 1, QTableWidgetItem(podsumowanie.razem_tekst)
        )

        self._pokaz_artefakty(podsumowanie.artefakty)

        if podsumowanie.suma_kontrolna:
            self._suma_kontrolna.setText(
                f"{podsumowanie.suma_kontrolna}\n"
                f"Wersja reguł: {podsumowanie.wersja_regul}"
            )
        else:
            # Suma kontrolna powstaje przy pieczęci. Dla
            # miesiąca otwartego pusty napis jest PRAWDĄ, a nie brakiem
            # do zapełnienia czymkolwiek.
            self._suma_kontrolna.setText(
                "Miesiąc nie jest jeszcze zamknięty — sumy kontrolnej nie ma. "
                "Powstanie przy zapisie zamknięcia.\n"
                f"Wersja reguł: {podsumowanie.wersja_regul}"
            )

        self._pokaz_werdykt(podsumowanie)
        self._ustaw_stan_przyciskow()

    def _pokaz_artefakty(self, artefakty: tuple[Artefakt, ...]) -> None:
        self._tabela_artefaktow.setRowCount(len(artefakty))
        for wiersz, artefakt in enumerate(artefakty):
            self._tabela_artefaktow.setItem(wiersz, 0, QTableWidgetItem(artefakt.nazwa))
            self._tabela_artefaktow.setItem(wiersz, 1, QTableWidgetItem(artefakt.format))
            self._tabela_artefaktow.setItem(
                wiersz, 2, QTableWidgetItem("Gotowy" if artefakt.gotowy else "Niedostępne")
            )
            self._tabela_artefaktow.setItem(wiersz, 3, QTableWidgetItem(artefakt.sciezka))
        self._panel_artefaktow.ustaw_pliki([a.sciezka for a in artefakty if a.gotowy and a.sciezka])

    def _pokaz_werdykt(self, podsumowanie: PodsumowanieZamkniecia) -> None:
        """Karta werdyktu (prawa kolumna) plus zdanie o stanie okresu.

        Karta odpowiada na jedno pytanie — czy wolno zamknąć — i bierze
        odpowiedź wyłącznie z `mozna_zamknac`/`powod_odmowy`. Zdanie pod
        nią opisuje stany, które warunku NIE zmieniają (pusty miesiąc,
        brak reguł), więc nie mogą się do niej wmieszać."""
        if podsumowanie.zamkniety:
            # Stan 8 — osobny wariant karty, bo „nie można zamknąć" i
            # „już zamknięty" to komunikaty o dwóch różnych sytuacjach.
            data = podsumowanie.zamknieto_ts or "—"
            self._karta_werdyktu.setText(
                f"<b>{_nazwa_miesiaca(podsumowanie.okres)} zamknięty {data}</b><br>"
                "Księga tego miesiąca jest zapieczętowana. Program nie ma "
                "funkcji otwierającej miesiąc z powrotem."
            )
        elif podsumowanie.mozna_zamknac:
            self._karta_werdyktu.setText(
                "<b>Wszystkie warunki spełnione</b><br>"
                "Nic nie blokuje zamknięcia tego miesiąca."
            )
        else:
            self._karta_werdyktu.setText(
                "<b>Nie można zamknąć miesiąca</b><br>"
                f"{podsumowanie.powod_odmowy}"
            )

        zdania: list[str] = []
        if podsumowanie.poza_zakresem_ksiegi:
            # Stan 4.
            zdania.append(
                "Miesiąc poza zakresem prowadzonej księgi — zamknięcie nie "
                "dotyczy tego okresu."
            )
        elif podsumowanie.pusty:
            # Stan 3. Osobno od stanu 4, bo „nie ma czego zamykać" i „to
            # nie ten okres" wymagają od właściciela innych działań.
            zdania.append(
                f"Brak wpisów KPiR w {podsumowanie.okres} — nie ma czego zamykać."
            )
        self._zdanie_stanu.setText("\n".join(zdania))

        # Stan 9 — pas ostrzegawczy; NIE wyłącza przycisku.
        self._pas_regul.setText(podsumowanie.ostrzezenie_regul)
        self._pas_regul.setVisible(bool(podsumowanie.ostrzezenie_regul))

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        if id_polecenia == _POL_PODSUMOWANIE:
            # Stan 5. Widok sprzed błędu MUSI zniknąć: lista kontrolna z
            # poprzedniego, udanego biegu czytałaby się jako odpowiedź na
            # bieżące żądanie, a pusta tabela bez zdania — jako „nic nie
            # blokuje". Oba twierdzenia są mocniejsze niż to, co program
            # w tej chwili wie, a na ich podstawie klika się operację
            # nieodwracalną.
            self._podsumowanie = None
            self._wyczysc_widok()
            self._powod_bez_danych = _POWOD_BLAD_ODCZYTU
            self._zdanie_stanu.setText(
                "Błąd odczytu — stan rozliczenia jest nieznany, nie potwierdzony "
                "jako gotowy do zamknięcia. Napraw przyczynę błędu poniżej i "
                "naciśnij „Pokaż” ponownie."
            )
            self._ustaw_stan_przyciskow()
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _powod_wylaczenia(self) -> str:
        podsumowanie = self._podsumowanie
        if podsumowanie is None:
            return self._powod_bez_danych
        if podsumowanie.zamkniety:
            # Stan 8: odmowa `kpir.miesiac_juz_zamkniety` nie ma prawa
            # dojść do użytkownika jako wyjątek — ekran wie to wcześniej.
            return "Miesiąc jest już zamknięty."
        return podsumowanie.powod_odmowy

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        podsumowanie = self._podsumowanie
        # Bramka jest DOKŁADNIE `mozna_zamknac` z warstwy usług — patrz
        # docstring modułu. `ostrzezenie_regul` (stan 9) tu nie wchodzi
        # świadomie: brak stawek nie blokuje czynności księgowej.
        mozna = not zajety and podsumowanie is not None and podsumowanie.mozna_zamknac
        self._przycisk_zamknij.setEnabled(mozna)
        furtka = not zajety and podsumowanie is not None and podsumowanie.furtka
        self._przycisk_mimo_ostrzezen.setVisible(furtka)
        self._przycisk_mimo_ostrzezen.setEnabled(furtka)

        powod = "" if mozna else self._powod_wylaczenia()
        self._przycisk_zamknij.setToolTip(powod)
        self._powod_przycisku.setText(powod)

        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Wczytywanie…")
        else:
            self._zajetosc.ukryj()

    # --- akcje ---

    def _zamknij_miesiac(self) -> None:
        podsumowanie = self._podsumowanie
        if podsumowanie is None:
            return
        # Który to tor — pyta `PodsumowanieZamkniecia`, nie `cfg` i nie
        # napis na ekranie. `okres_obrotowy_id` jest wypełniony DOKŁADNIE
        # dla podmiotu na księgach rachunkowych (`uslugi.rozliczenie
        # .podsumowanie_zamkniecia`), a jednostką zamknięcia jest tam
        # OKRES, nie miesiąc.
        if podsumowanie.okres_obrotowy_id is None:
            # Potwierdzenie jest bezwzględne — bez `exec == Accepted`
            # żadna mutacja nie wychodzi z tego ekranu.
            dialog = _PotwierdzZamkniecieKroku7Dialog(podsumowanie.okres, self)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
        elif not self._potwierdz_domkniecie(podsumowanie):
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ,
            polecenia.domknij_miesiac,
            okres=podsumowanie.okres,
            opis=f"Zamknięcie miesiąca {podsumowanie.okres} (krok 7 z 7).",
        )

    def _zamknij_miesiac_mimo_ostrzezen(self) -> None:
        podsumowanie = self._podsumowanie
        if podsumowanie is None:
            return
        dialog = ZamknijMimoOstrzezenDialog(podsumowanie.okres, podsumowanie.problemy_obchodzalne, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if podsumowanie.okres_obrotowy_id is None:
            # Miesiąc w KPiR zamyka się nieodwracalnie, więc furtka pokazuje to samo ostrzeżenie co zwykłe zamknięcie.
            potwierdzenie = _PotwierdzZamkniecieKroku7Dialog(podsumowanie.okres, self)
            if potwierdzenie.exec() != QDialog.DialogCode.Accepted:
                return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZAMKNIJ,
            polecenia.domknij_miesiac,
            okres=podsumowanie.okres,
            mimo_ostrzezen=True,
            uzasadnienie=dialog.uzasadnienie(),
            opis=f"Zamknięcie miesiąca {podsumowanie.okres} mimo ostrzeżeń.",
        )

    def _potwierdz_domkniecie(self, podsumowanie: PodsumowanieZamkniecia) -> bool:
        """Potwierdzenie MIĘKKIEGO domknięcia miesiąca spółki.

        Osobne od `_PotwierdzZamkniecieKroku7Dialog`, bo tamto jest
        `dialogi.OknoPotwierdzenia` — jedynym miejscem CZERWONEGO
        przycisku w programie, zarezerwowanym dla operacji
        NIEODWRACALNYCH. Domknięcie miesiąca spółki jest odwracalne
        (`uslugi.rozliczenie.domknij_miesiac`: nie pieczętuje, nie liczy
        sumy kontrolnej, nie blokuje dopisania dekretu), więc czerwony
        przycisk i słowo „NIEODWRACALNE" byłyby tu FAŁSZEM o skutkach
        czynności — i to fałszem w stronę, która straszy.

        Nazwa okresu obrotowego idzie z `PodsumowanieZamkniecia
        .okres_obrotowy_nazwa`: pole miało do tej pory zero konsumentów,
        a docstring twierdził, że ekran go używa."""
        odpowiedz = QMessageBox.question(
            self,
            f"Domknij miesiąc {podsumowanie.okres}",
            f"Domknąć miesiąc {podsumowanie.okres} "
            f"({_nazwa_miesiaca(podsumowanie.okres)}) w okresie obrotowym "
            f"„{podsumowanie.okres_obrotowy_nazwa}”?\n\n"
            "To NIE jest pieczęć, tylko domknięcie ODWRACALNE: księgi zamyka "
            "się za OKRES obrotowy (art. 12 ust. 2 ustawy o rachunkowości), a "
            "dekret do domkniętego miesiąca nadal wolno dopisać. Domknięcie "
            "zostawia w dzienniku zdarzeń ślad z listą warunków, które w tej "
            "chwili były spełnione.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return odpowiedz == QMessageBox.StandardButton.Yes
