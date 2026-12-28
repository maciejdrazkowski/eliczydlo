"""Ekran „Rozliczenie miesiąca — Wysyłki" (krok 5 z 7).

## Dwa wiersze: JPK_V7M i KSeF

W `uslugi.rozliczenie.wysylki_miesiaca` „PIT-36L / zaliczka" i „ZUS DRA"
NIE są wysyłkami (program nie ma modułu e-Deklaracje ani klienta
e-ZUS), a KSeF — realna wysyłka — ma swój wiersz. Ekran pokazuje więc
DWA wiersze (JPK_V7M, KSeF), oba czysto informacyjne poza jednym
przyciskiem.

## Jedna akcja

Jest tylko JEDEN przycisk ze skutkiem: „Zatwierdź
i wyślij" dla JPK_V7M — nieodwracalny, więc idzie przez ISTNIEJĄCY
`gui.dialogi_jpk.PotwierdzenieWysylkiJPKDialog` (ten sam, którego już
używa `EkranVatJpk._wyslij` — ten ekran generuje `DaneOkresuJPK` samemu,
przez ISTNIEJĄCY `pobierz_dane_okresu_jpk`, żeby nie zależeć od tego, czy
użytkownik wcześniej odwiedził „VAT i JPK") i ISTNIEJĄCY `wyslij_jpk_v7m`
adapter. KSeF nie dostaje przycisku — rozstrzyganie otwartych prób
(`ksef rozstrzygnij`) i ponowna wysyłka żyją na innych ekranach (Faktury
sprzedaży, `ksef proby`); ten ekran o tym mówi, nie robi tego za nie.

## Pełny tekst `rozwiazanie`, nie skrót

Blokady wysyłki (`stan.problemy` filtrowane po `blokuje_wysylke`) mają
pole `rozwiazanie` z gotowym, WYKONYWALNYM poleceniem CLI — z
konkretnym `--faktura-id` tam, gdzie dotyczy. Ekran pokazuje ten
tekst W CAŁOŚCI w osobnej, zaznaczalnej etykiecie pod tabelą (nie w
komórce tabeli — wielolinijkowe polecenie z `--faktura-id` nie zmieściłoby
się czytelnie, a skrócenie do wielokropka zostawiłoby blokadę bez
drogi wyjścia)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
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
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.dialogi_jpk import PotwierdzenieWysylkiJPKDialog
from eliczydlo.gui.pliki_zdalne import PanelPlikowSerwera
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.stan_aplikacji import StanAplikacji
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.gui.watek_zdalny import potwierdzone_w_dialogu
from eliczydlo.jpk.dane import DaneOkresuJPK
from eliczydlo.jpk.dane import DaneKwartaluV7K
from eliczydlo.uslugi.jpk import KOD_WYNIK_NIEZNANY, srodowisko_wysylki_jpk
from eliczydlo.uslugi.rozliczenie import PozycjaWysylki, Problem, StanRozliczenia, WysylkiMiesiaca
from eliczydlo.uslugi.zlozenia import KANALY, STATUSY, Zlozenie

_POL_STAN = "wysylki_stan"
_POL_WYSYLKI = "wysylki_dane"
_POL_DANE_JPK = "wysylki_dane_jpk"
_POL_DANE_KWARTAL = "wysylki_dane_kwartal"
_POL_WYSLIJ = "wysylki_wyslij"
_POL_ZLOZENIA = "wysylki_zlozenia"
_POL_ODNOTUJ = "wysylki_odnotuj_zlozenie"
_POL_ZMIEN_STATUS = "wysylki_zmien_status_zlozenia"
#: Odczyty stanu wysyłek (bez zapisu): błąd połączenia przy nich to baner, nie okno błędu.
_ODCZYTY_WYSYLEK = frozenset({_POL_STAN, _POL_WYSYLKI, _POL_DANE_JPK, _POL_DANE_KWARTAL, _POL_ZLOZENIA})


def _id_piatki(polecenie: str, okres: str) -> tuple[str, str]:
    """Identyfikator odczytu piątki niesie miesiąc. Odpowiedź za inny miesiąc ma inny identyfikator,
    więc nie zdejmuje oczekiwania ani nie wchodzi na ekran."""
    return (polecenie, okres)


def _stala_zlecenia(id_polecenia: object) -> object:
    """Stała polecenia z identyfikatora piątki albo sam identyfikator, gdy to nie piątka."""
    return id_polecenia[0] if isinstance(id_polecenia, tuple) else id_polecenia


_KOLUMNY_PROBLEMOW = ("Priorytet", "Nr dokumentu", "Problem", "Przejdź do")
_KOLUMNY_ZLOZEN = (
    "Złożono",
    "Dokument",
    "Okres",
    "Status",
    "Identyfikator",
    "Kwota",
    "Potwierdzenie",
)

#: Podpowiedzi nazw dokumentów — pole zostaje edytowalne, bo lista
#: dokumentów składanych poza programem nie jest zamknięta.
_PODPOWIEDZI_RODZAJU = (
    "ZUS DRA",
    "ZUS RCA",
    "PIT-36L",
    "PIT-11",
    "VAT-R",
    "CEIDG-1",
)


class _PanelPozycji(QGroupBox):
    """Jeden wiersz wysyłki (JPK_V7M albo KSeF) — cztery etapy w
    poziomie, jako etykiety `nazwa: status (opis)`."""

    def __init__(self, tytul: str, parent=None) -> None:
        super().__init__(tytul, parent)
        self._podpis = QLabel("")
        self._etapy = QLabel("")
        self._etapy.setWordWrap(True)
        self._powod = QLabel("")
        self._powod.setWordWrap(True)
        uklad = QVBoxLayout(self)
        uklad.addWidget(self._podpis)
        uklad.addWidget(self._etapy)
        uklad.addWidget(self._powod)

    def ustaw(self, pozycja: PozycjaWysylki) -> None:
        self._podpis.setText(pozycja.podpis)
        self._etapy.setText(
            " → ".join(
                f"{etap.nazwa}: {etap.status}" + (f" ({etap.opis})" if etap.opis else "")
                for etap in pozycja.etapy
            )
        )
        self._powod.setText(pozycja.powod_odmowy)

    def ustaw_tytul(self, tytul: str) -> None:
        """Nagłówek panelu idzie ZA danymi (`PozycjaWysylki.nazwa`): ten
        sam ekran pokazuje dziś JPK_V7M albo JPK_V7K wg metody podatnika,
        a tytuł rozstrzygnięty w GUI i nieczytany z domeny opisywałby
        niewłaściwy rodzaj pliku (decyzja kroku 5)."""
        self.setTitle(tytul)

    def wyczysc(self) -> None:
        self._podpis.setText("")
        self._etapy.setText("")
        self._powod.setText("")

    def oznacz_blad(self, komunikat: str) -> None:
        """Stan 5 dla TEGO panelu: pusto (jak `wyczysc`) nie odróżnia się
        wizualnie od "jeszcze nic nie wczytano", a błąd odczytu tego jednego
        źródła (JPK_V7M albo KSeF osobno — oba pobrania są niezależne) ma
        zostać nazwany, nie po prostu wyciszony do pustych etykiet."""
        self._podpis.setText(komunikat)
        self._etapy.setText("")
        self._powod.setText("")


class _DialogOdnotujZlozenie(QDialog):
    """Odhaczenie dokumentu, który poszedł do urzędu POZA programem.

    Dialog niczego nie wysyła i tego nie udaje: ZUS nie ma API dla
    płatnika, a e-Deklaracje wymagają podpisu, którego program nie
    złoży. Pola przepisuje się
    z POTWIERDZENIA urzędu — dlatego żadne z nich nie ma wartości
    domyślnej poza okresem widocznym na ekranie i statusem."""

    def __init__(self, okres: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Odnotuj złożenie")

        self._kanal = QComboBox()
        for kanal in KANALY:
            self._kanal.addItem(kanal)
        # Bez domyślnego kanału i statusu: złożenie wybiera człowiek, a pusty wybór odmawia w usłudze.
        self._kanal.setCurrentIndex(-1)
        self._rodzaj = QComboBox()
        self._rodzaj.setEditable(True)
        for rodzaj in _PODPOWIEDZI_RODZAJU:
            self._rodzaj.addItem(rodzaj)
        self._rodzaj.setCurrentText("")
        self._zlozono = QLineEdit()
        self._zlozono.setPlaceholderText("RRRR-MM-DD albo RRRR-MM-DD GG:MM")
        self._okres = QLineEdit(okres)
        self._okres.setPlaceholderText("RRRR-MM albo RRRR; PIT-36L i PIT-11 tylko RRRR; puste dla bezokresowego")
        self._status = QComboBox()
        for status in STATUSY:
            self._status.addItem(status)
        self._status.setCurrentIndex(-1)
        self._identyfikator = QLineEdit()
        self._identyfikator.setPlaceholderText("numer nadany przez urząd albo portal")
        self._kwota = QLineEdit()
        self._potwierdzenie = QLineEdit()
        self._potwierdzenie.setPlaceholderText("ścieżka do pobranego UPO/poświadczenia")
        self._uwagi = QLineEdit()

        formularz = QFormLayout()
        formularz.addRow("Kanał:", self._kanal)
        formularz.addRow("Dokument:", self._rodzaj)
        formularz.addRow("Data złożenia:", self._zlozono)
        formularz.addRow("Okres:", self._okres)
        formularz.addRow("Status:", self._status)
        formularz.addRow("Identyfikator:", self._identyfikator)
        formularz.addRow("Kwota:", self._kwota)
        formularz.addRow("Potwierdzenie:", self._potwierdzenie)
        formularz.addRow("Uwagi:", self._uwagi)

        wyjasnienie = QLabel(
            "Wpis zostanie oznaczony jako złożony ręcznie. Program tych "
            "dokumentów nie wysyła i rejestr ma o tym mówić wprost."
        )
        wyjasnienie.setWordWrap(True)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(formularz)
        uklad.addWidget(wyjasnienie)
        uklad.addWidget(przyciski)

    def accept(self) -> None:
        """Brak kanału, nazwy dokumentu, daty złożenia albo statusu zatrzymuje się przed zamknięciem: dialog zostaje
        z wpisanymi polami i mówi, czego brakuje. Wartości domyślnej nie ma, bo złożenie wybiera człowiek."""
        dane = self.dane()
        brakuje = [
            etykieta
            for etykieta, wartosc in (
                ("kanału", dane["kanal"]),
                ("nazwy dokumentu", dane["rodzaj"]),
                ("daty złożenia", dane["zlozono"]),
                ("statusu", dane["status"]),
            )
            if not wartosc
        ]
        if brakuje:
            QMessageBox.warning(
                self,
                "Brak danych",
                "Brakuje: " + ", ".join(brakuje) + ". Przepisz je z potwierdzenia urzędu.",
            )
            return
        super().accept()

    def dane(self) -> dict[str, str | None]:
        """Wartości pól; puste pola oddaje jako `None`, nie jako `""`.

        Pusty napis w bazie udawałby wypełnione pole — a te dane idą
        z potwierdzenia urzędu albo nie ma ich wcale."""

        def albo_nic(tekst: str) -> str | None:
            oczyszczony = tekst.strip()
            return oczyszczony or None

        return {
            "kanal": self._kanal.currentText(),
            "rodzaj": self._rodzaj.currentText().strip(),
            "zlozono": self._zlozono.text().strip(),
            "status": self._status.currentText(),
            "okres": albo_nic(self._okres.text()),
            "identyfikator": albo_nic(self._identyfikator.text()),
            "kwota": albo_nic(self._kwota.text()),
            "sciezka_potwierdzenia": albo_nic(self._potwierdzenie.text()),
            "uwagi": albo_nic(self._uwagi.text()),
        }


class EkranWysylkiMiesiaca(QWidget):
    def __init__(
        self,
        cfg: Konfiguracja,
        watek: WatekBazy,
        stan: StanAplikacji,
        parent=None,
        *,
        http_klient_testowy: object | None = None,
    ) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._stan_aplikacji = stan
        self._http_klient_testowy = http_klient_testowy

        self._stan: StanRozliczenia | None = None
        self._wysylki: WysylkiMiesiaca | None = None
        self._dane_jpk: DaneOkresuJPK | None = None
        self._dane_kwartalu: DaneKwartaluV7K | None = None
        self._problemy: tuple[Problem, ...] = ()
        self._zlozenia: tuple[Zlozenie, ...] = ()
        #: Zapytania bieżącego okresu, na które nie przyszła jeszcze odpowiedź (C119#5).
        self._czeka: set[object] = set()
        self._okres_zlecenia: str | None = None
        self._odczyty_zarejestrowane: set[tuple[str, str]] = set()

        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Wysyłki (krok 5 z 7)")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        self._baner = QLabel()
        self._baner.setWordWrap(True)

        # --- blokady (stan.problemy filtrowane po blokuje_wysylke) ---
        self._tabela_problemow = QTableWidget(0, len(_KOLUMNY_PROBLEMOW))
        self._tabela_problemow.setHorizontalHeaderLabels(_KOLUMNY_PROBLEMOW)
        self._tabela_problemow.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_problemow.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._tabela_problemow.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._tabela_problemow.verticalHeader().setVisible(False)
        # Naprawa: `zastosuj_wyglad_tabeli` ustawia WSZYSTKIE
        # kolumny na `Interactive` (`powloka.py`) — wołane PO trybach per
        # kolumna niżej kasowałoby `Stretch`/`ResizeToContents` z powrotem
        # na `Interactive`. Wzorzec `ksiegi_dziennik.py:148-153`: najpierw
        # wygląd, potem tryby kolumn.
        zastosuj_wyglad_tabeli(self._tabela_problemow)
        naglowek_problemow = self._tabela_problemow.horizontalHeader()
        naglowek_problemow.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_problemow.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        naglowek_problemow.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        naglowek_problemow.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela_problemow.selectionModel().selectionChanged.connect(
            self._selekcja_problemu_zmieniona
        )

        self._etykieta_rozwiazanie = QLabel(
            "Zaznacz problem powyżej, żeby zobaczyć pełne polecenie rozwiązania."
        )
        self._etykieta_rozwiazanie.setWordWrap(True)
        self._etykieta_rozwiazanie.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        grupa_blokady = QGroupBox("Zablokowane przez")
        uklad_blokady = QVBoxLayout(grupa_blokady)
        uklad_blokady.addWidget(self._tabela_problemow)
        uklad_blokady.addWidget(self._etykieta_rozwiazanie)

        # --- dwie pozycje: JPK (V7M albo V7K wg metody z profilu), KSeF ---
        # Tytuł „JPK” zniknie, jak tylko `_pokaz_wysylki` wrzuci właściwą
        # nazwę z danych (`ustaw_tytul`) — pozycja startowa nie twierdzi
        # metody, której jeszcze nie znamy.
        self._panel_jpk = _PanelPozycji("JPK")
        self._panel_ksef = _PanelPozycji("KSeF")
        pasek_pozycji = QHBoxLayout()
        pasek_pozycji.addWidget(self._panel_jpk)
        pasek_pozycji.addWidget(self._panel_ksef)

        # --- trzeci tor: dokumenty złożone POZA programem ---
        #
        # Panele wyżej opisują dwa tory, które program wykonuje sam.
        # ZUS DRA i e-Deklaracje idą przez cudze portale („Poza
        # zakresem "), więc program nie ma o nich żadnego śladu — a to
        # jest różnica między „nie złożono" a „nie wiadomo". Ta tabela
        # pokazuje rejestr złożeń (migracja 0038), przycisk pozwala
        # odhaczyć dokument po złożeniu go w portalu.
        self._tabela_zlozen = QTableWidget(0, len(_KOLUMNY_ZLOZEN))
        self._tabela_zlozen.setHorizontalHeaderLabels(_KOLUMNY_ZLOZEN)
        self._tabela_zlozen.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela_zlozen.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._tabela_zlozen.verticalHeader().setVisible(False)
        zastosuj_wyglad_tabeli(self._tabela_zlozen)
        # Bez kolumny rozciągania: identyfikator i potwierdzenie mogą być bardzo długie, a wtedy
        # kolumna rozciągana zwija się do zera. Nadmiar przewija się w bok, jak w Historii.
        self._tabela_zlozen.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)

        self._przycisk_odnotuj = QPushButton("Odnotuj złożenie…")
        self._przycisk_odnotuj.clicked.connect(self._odnotuj_zlozenie)
        self._przycisk_status = QPushButton("Zmień status…")
        self._przycisk_status.clicked.connect(self._zmien_status_zlozenia)

        pasek_zlozen = QHBoxLayout()
        pasek_zlozen.addWidget(self._przycisk_odnotuj)
        pasek_zlozen.addWidget(self._przycisk_status)
        pasek_zlozen.addStretch()

        grupa_zlozen = QGroupBox("Złożone poza programem (ZUS, e-Deklaracje, CEIDG)")
        uklad_zlozen = QVBoxLayout(grupa_zlozen)
        uklad_zlozen.addWidget(self._tabela_zlozen)
        # Poświadczenie zaznaczonego wpisu leży na serwerze (tryb zdalny): pobranie i otwarcie.
        self._panel_potwierdzenia = PanelPlikowSerwera(watek, self, nazwa_rodzaju="poświadczenie")
        self._panel_potwierdzenia.setObjectName("wysylki_poswiadczenie_serwera")
        uklad_zlozen.addWidget(self._panel_potwierdzenia)
        self._tabela_zlozen.itemSelectionChanged.connect(self._selekcja_zlozenia_zmieniona)
        uklad_zlozen.addLayout(pasek_zlozen)
        self._grupa_zlozen = grupa_zlozen

        self._przycisk_wyslij = QPushButton("Zatwierdź i wyślij (JPK)")
        # Naprawa: jedyna główna akcja tego ekranu — wzorzec
        # `kreator_faktury.py:_przycisk_wystaw`.
        self._przycisk_wyslij.setProperty("rola", "glowny")
        self._przycisk_wyslij.setEnabled(False)
        self._przycisk_wyslij.clicked.connect(self._wyslij)

        # Stan 6:
        # dedykowana etykieta, ODDZIELNA od `_baner` (który mówi o
        # blokadach z kroków 1-3). Nie jest czyszczona przez odświeżenie
        # danych po nieudanej wysyłce (`_blad`/`_pokaz`) — tylko przez nową
        # próbę wysyłki, udaną wysyłkę albo zmianę podmiotu — inaczej
        # zniknęłaby, zanim właściciel zdążyłby ją przeczytać.
        self._etykieta_usluga_niedostepna = QLabel("")
        self._etykieta_usluga_niedostepna.setWordWrap(True)

        # Karta „Wysyłki" grupuje baner,
        # blokady, dwa panele pozycji i przycisk mutujący pod jednym
        # tytułem.
        self._karta_wysylki = Karta("Wysyłki")
        self._karta_wysylki.dodaj(self._baner)
        self._karta_wysylki.dodaj(grupa_blokady)
        self._karta_wysylki.uklad.addLayout(pasek_pozycji)
        self._karta_wysylki.dodaj(self._grupa_zlozen)
        self._karta_wysylki.dodaj(self._etykieta_usluga_niedostepna)
        self._karta_wysylki.dodaj(self._przycisk_wyslij)

        # Stan 3 (pusty pierwotny): zanim właściciel wpisze okres i
        # naciśnie „Pokaż" ani razu, ekran wyjaśnia, co pokaże, zamiast
        # gołej karty bez treści.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Wysyłki”.",
            "To nie jest pusty widok. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć stan wysyłek JPK i KSeF "
            "za ten okres.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i odśwież ekran, a stan wysyłek wróci z serwera.",
            parent=self,
        )

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._banner_polaczenia)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_wysylki, 1)
        uklad.addStretch()

        # Zasłona zajętości — patrz uzasadnienie w
        # `kontrola_miesiaca.py`, ten sam wzorzec.
        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_STAN,
            _POL_WYSYLKI,
            _POL_DANE_JPK,
            _POL_DANE_KWARTAL,
            _POL_WYSLIJ,
            _POL_ZLOZENIA,
            _POL_ODNOTUJ,
            _POL_ZMIEN_STATUS,
        ):
            router.zarejestruj(id_polecenia, self._blad)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_wysylki.setVisible(pokazano)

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
        self._pokazano_wyniki(True)
        # Dane poprzedniego okresu schodzą od razu: inaczej nowy stan łączy się z kwotami starego okresu (C119#5).
        self._stan = None
        self._wysylki = None
        self._dane_jpk = None
        self._dane_kwartalu = None
        self._problemy = ()
        self._zlozenia = ()
        self._zarejestruj_odczyty(okres)
        self._czeka = {_id_piatki(p, okres) for p in _ODCZYTY_WYSYLEK}
        #: Miesiąc ostatnio zleconej piątki. Odpowiedź za inny miesiąc (spóźniona z poprzedniej zmiany) nie zdejmuje oczekiwania.
        self._okres_zlecenia = okres
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _id_piatki(_POL_STAN, okres), polecenia.pobierz_stan_rozliczenia_miesiaca, okres
        )
        self._kontekst.wyslij(
            self._watek, _id_piatki(_POL_WYSYLKI, okres), polecenia.pobierz_wysylki_miesiaca, okres
        )
        self._kontekst.wyslij(
            self._watek, _id_piatki(_POL_DANE_JPK, okres), polecenia.pobierz_dane_okresu_jpk, okres
        )
        # Kwoty kwartału osobno: potwierdzenie wysyłki JPK_V7K pokazuje
        # kwoty DEKLARACJI KWARTALNEJ (`zbierz_kwartal`), nie miesięczne
        # sumy `pobierz_dane_okresu_jpk` — to różnica treści pliku, nie
        # dwie drogi do tej samej liczby.
        self._kontekst.wyslij(
            self._watek, _id_piatki(_POL_DANE_KWARTAL, okres), polecenia.pobierz_dane_kwartalu_v7k, okres
        )
        self._kontekst.wyslij(
            self._watek, _id_piatki(_POL_ZLOZENIA, okres), polecenia.pobierz_zlozenia_miesiaca, okres
        )

    def _zarejestruj_odczyty(self, okres: str) -> None:
        """Router błędów przyjmuje jednego właściciela na `id`, więc każdy identyfikator piątki za dany miesiąc
        rejestruje się raz, przed zleceniem. Bez tego błąd odczytu wpada w `RouterBledow` zamiast na ekran."""
        for polecenie in _ODCZYTY_WYSYLEK:
            id_piatki = _id_piatki(polecenie, okres)
            if id_piatki not in self._odczyty_zarejestrowane:
                self._watek.router_bledow.zarejestruj(id_piatki, self._blad)
                self._odczyty_zarejestrowane.add(id_piatki)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        self._stan = None
        self._wysylki = None
        self._dane_jpk = None
        self._dane_kwartalu = None
        self._problemy = ()
        self._baner.setText("")
        self._tabela_problemow.setRowCount(0)
        self._etykieta_rozwiazanie.setText(
            "Zaznacz problem powyżej, żeby zobaczyć pełne polecenie rozwiązania."
        )
        self._panel_jpk.wyczysc()
        self._panel_ksef.wyczysc()
        self._zlozenia = ()
        self._tabela_zlozen.setRowCount(0)
        self._etykieta_usluga_niedostepna.setText("")
        self._czeka.clear()
        # Naprawa: odpowiedź w locie po zmianie podmiotu ginie w
        # `PowlokaEkranu` (rewizja się zmieniła, `_wynik_gotowy` ją
        # odrzuca) — nic już nie zdejmie zasłony za nas, trzeba tu.
        self._ustaw_zajety(False)
        self._pokazano_wyniki(False)
        self._ustaw_stan_przyciskow()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if isinstance(id_polecenia, tuple) and id_polecenia[1] != self._okres_zlecenia:
            # Spóźniona odpowiedź piątki zleconej za inny miesiąc: nie wpisuje się i nie zdejmuje oczekiwania.
            return
        id_polecenia_stala = _stala_zlecenia(id_polecenia)
        if id_polecenia_stala in _ODCZYTY_WYSYLEK:
            self._banner_polaczenia.hide()
        if id_polecenia_stala == _POL_STAN:
            self._odebrano(id_polecenia)
            self._pokaz_stan(wynik)  # type: ignore[arg-type]
        elif id_polecenia_stala == _POL_WYSYLKI:
            self._odebrano(id_polecenia)
            self._pokaz_wysylki(wynik)  # type: ignore[arg-type]
        elif id_polecenia_stala == _POL_DANE_JPK:
            self._dane_jpk = wynik  # type: ignore[assignment]
            self._odebrano(id_polecenia)
        elif id_polecenia_stala == _POL_DANE_KWARTAL:
            self._dane_kwartalu = wynik  # type: ignore[assignment]
            self._odebrano(id_polecenia)
        elif id_polecenia_stala == _POL_ZLOZENIA:
            self._odebrano(id_polecenia)
            self._pokaz_zlozenia(wynik)  # type: ignore[arg-type]
        elif id_polecenia_stala == _POL_ODNOTUJ:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Odnotowano",
                "Złożenie zapisane w rejestrze. Wpis mówi, że dokument "
                "złożył człowiek — program tego kanału nie wysyła.",
            )
            self._pokaz()
        elif id_polecenia == _POL_ZMIEN_STATUS:
            self._ustaw_zajety(False)
            QMessageBox.information(
                self,
                "Zmieniono status",
                "Status złożenia zapisany w rejestrze. Zmiana jest w dzienniku zdarzeń.",
            )
            self._pokaz()
        elif id_polecenia == _POL_WYSLIJ:
            self._ustaw_zajety(False)
            self._etykieta_usluga_niedostepna.setText("")
            QMessageBox.information(
                self,
                "Wysłano",
                "Wysyłka "
                + (self._wysylki.pozycje[0].nazwa if self._wysylki else "JPK")
                + " zakończona — sprawdź szczegóły na ekranie „VAT i JPK”.",
            )
            self._pokaz()

    def _pokaz_stan(self, stan: StanRozliczenia) -> None:
        self._stan = stan
        self._problemy = tuple(p for p in stan.problemy if p.blokuje_wysylke)
        self._tabela_problemow.setRowCount(len(self._problemy))
        for wiersz, problem in enumerate(self._problemy):
            self._tabela_problemow.setItem(
                wiersz, 0, QTableWidgetItem(problem.priorytet)
            )
            self._tabela_problemow.setItem(
                wiersz, 1, QTableWidgetItem(problem.numer_dokumentu)
            )
            self._tabela_problemow.setItem(wiersz, 2, QTableWidgetItem(problem.opis))
            self._tabela_problemow.setItem(
                wiersz, 3, QTableWidgetItem(problem.cel_nawigacji)
            )
        self._selekcja_problemu_zmieniona()

        if stan.braki_konfiguracji:
            self._baner.setText(
                "Brak konfiguracji wymaganej do wysyłki: "
                + "; ".join(stan.braki_konfiguracji)
            )
        elif self._problemy:
            cele = sorted({p.cel_nawigacji for p in self._problemy})
            self._baner.setText(
                f"Wysyłki zablokowane przez {len(self._problemy)} "
                + ("problem" if len(self._problemy) == 1 else "problemy" if len(self._problemy) < 5 else "problemów")
                + f" wcześniejszych kroków. Przejdź do: {', '.join(cele)}."
            )
        else:
            self._baner.setText(f"Brak blokad wysyłki dla {stan.okres}.")
        self._ustaw_stan_przyciskow()

    def _pokaz_wysylki(self, wysylki: WysylkiMiesiaca) -> None:
        self._wysylki = wysylki
        jpk, ksef = wysylki.pozycje
        # Tytuł panelu Z danych, nie z GUI: `PozycjaWysylki.nazwa` mówi
        # JPK_V7M, JPK_V7K albo „JPK” (metoda nieznana) — decyzja kroku 5.
        self._panel_jpk.ustaw_tytul(jpk.nazwa)
        self._panel_jpk.ustaw(jpk)
        self._panel_ksef.ustaw(ksef)
        self._ustaw_stan_przyciskow()

    def _pokaz_zlozenia(self, zlozenia: tuple[Zlozenie, ...]) -> None:
        self._grupa_zlozen.setTitle(
            "Złożone poza programem (ZUS, e-Deklaracje, CEIDG)"
        )
        self._zlozenia = zlozenia
        self._tabela_zlozen.setRowCount(len(zlozenia))
        for wiersz, wpis in enumerate(zlozenia):
            komorki = (
                wpis.zlozono,
                wpis.rodzaj,
                wpis.okres or "bez okresu",
                wpis.status,
                wpis.identyfikator or "",
                wpis.kwota or "",
                # Brak ścieżki nazwany wprost: wpis bez pobranego
                # poświadczenia jest deklaracją, nie dowodem.
                wpis.sciezka_potwierdzenia or "brak pliku poświadczenia",
            )
            for kolumna, tekst in enumerate(komorki):
                self._tabela_zlozen.setItem(wiersz, kolumna, QTableWidgetItem(tekst))
        self._ustaw_stan_przyciskow()

    def _selekcja_zlozenia_zmieniona(self) -> None:
        indeksy = self._tabela_zlozen.selectionModel().selectedRows()
        sciezka = (
            self._zlozenia[indeksy[0].row()].sciezka_potwierdzenia
            if indeksy and indeksy[0].row() < len(self._zlozenia)
            else None
        )
        self._panel_potwierdzenia.ustaw_pliki([sciezka] if sciezka else [])

    def _selekcja_problemu_zmieniona(self) -> None:
        indeksy = self._tabela_problemow.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._problemy):
            self._etykieta_rozwiazanie.setText(
                "Zaznacz problem powyżej, żeby zobaczyć pełne polecenie rozwiązania."
            )
            return
        problem = self._problemy[indeksy[0].row()]
        self._etykieta_rozwiazanie.setText(f"Rozwiązanie:\n{problem.rozwiazanie}")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) nadpisywałby baner/panele opisem stanu, który nie
        # dotyczy podmiotu widocznego już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if isinstance(id_polecenia, tuple) and id_polecenia[1] != self._okres_zlecenia:
            # Błąd spóźnionej piątki zleconej za inny miesiąc: nie zdejmuje oczekiwania i nie pisze na ekran.
            return
        self._odebrano(id_polecenia)
        id_polecenia_stala = _stala_zlecenia(id_polecenia)

        if id_polecenia_stala == _POL_WYSLIJ:
            if getattr(wyjatek, "kod", None) == KOD_WYNIK_NIEZNANY:
                # Stan 6: bramka nie ODPOWIADA (timeout, połączenie
                # zerwane) — to nie jest odrzucenie (odmowa `jpk.bramka`, która
                # WCIĄŻ idzie do `pokaz_blad_domenowy` niżej, bo tam usługa
                # odpowiedziała i ma coś do powiedzenia). Właściciel ma
                # dostać trwałe zdanie NAZYWAJĄCE usługę. Treść z usługi mówi, żeby
                # nie wysyłać ponownie (deklaracja mogła dojść) i jak rozstrzygnąć próbę.
                self._etykieta_usluga_niedostepna.setText(
                    f"Bramka Ministerstwa Finansów (JPK) nie odpowiada. {wyjatek} "
                    "Dane o dotychczasowych wysyłkach poniżej pozostają aktualne."
                )
            else:
                pokaz_blad_domenowy(self, wyjatek)
            # `uslugi.jpk.wyslij_v7m_i_zapisz` wstawia wiersz do
            # `proba_wysylki_jpk` PRZED wywołaniem bramki i zamyka go
            # dopiero po sukcesie (patrz docstring tamtej funkcji) — KAŻDY
            # wyjątek stąd, sieciowy czy domenowy, zostawia więc otwartą,
            # nierozstrzygniętą próbę. Bez odświeżenia panel JPK_V7M
            # pokazywałby nieaktualne "można wysłać ponownie", mimo że baza
            # już wymaga rozstrzygnięcia starej próby najpierw — czyli
            # nieodświeżony panel czytany jako
            # "nic nie blokuje", kiedy coś blokuje.
            self._pokaz()
            return

        if id_polecenia_stala == _POL_STAN:
            # Stan 5: tabela blokad i baner sprzed TEGO zlecenia nie mogą
            # zostać widoczne jako aktualne — "Brak blokad wysyłki" sprzed
            # błędu wyglądałaby jak zielone światło, którego program
            # naprawdę nie wystawił.
            self._stan = None
            self._problemy = ()
            self._tabela_problemow.setRowCount(0)
            self._etykieta_rozwiazanie.setText(
                "Zaznacz problem powyżej, żeby zobaczyć pełne polecenie rozwiązania."
            )
            self._baner.setText(
                "Błąd odczytu — stan blokad wysyłki jest nieznany, nie „brak "
                "blokad”. Napraw przyczynę błędu poniżej i naciśnij „Pokaż” "
                "ponownie."
            )
            self._ustaw_stan_przyciskow()
        elif id_polecenia_stala == _POL_WYSYLKI:
            self._wysylki = None
            self._panel_jpk.oznacz_blad("Błąd odczytu — stan wysyłki JPK nieznany.")
            self._panel_ksef.oznacz_blad("Błąd odczytu — stan wysyłki KSeF nieznany.")
            self._ustaw_stan_przyciskow()
        elif id_polecenia_stala == _POL_DANE_KWARTAL:
            self._dane_kwartalu = None
            self._ustaw_stan_przyciskow()
        elif id_polecenia_stala == _POL_DANE_JPK:
            self._dane_jpk = None
            self._ustaw_stan_przyciskow()
        elif id_polecenia_stala == _POL_ZLOZENIA:
            # Pusta tabela po błędzie odczytu czytałaby się jak „nic nie
            # złożono" — a to jest dokładnie ta pomyłka, dla której ten
            # rejestr powstał.
            self._zlozenia = ()
            self._tabela_zlozen.setRowCount(0)
            self._grupa_zlozen.setTitle(
                "Złożone poza programem — BŁĄD ODCZYTU, stan rejestru nieznany"
            )
            self._ustaw_stan_przyciskow()

        # Odczyty stanu wysyłek bez połączenia to baner, nie okno błędu. Zapisy (wysyłka, odnotowanie) zostają oknem.
        if id_polecenia_stala in _ODCZYTY_WYSYLEK and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _odebrano(self, id_polecenia: object) -> None:
        """Zdejmuje oczekiwanie na odpowiedź `id_polecenia`. Zasłona schodzi dopiero, gdy przyszły wszystkie
        odpowiedzi tego okresu (C119#5): wcześniej przyciski i nowy stan łączyłyby się z danymi starego okresu."""
        self._czeka.discard(id_polecenia)
        self._ustaw_zajety(bool(self._czeka))

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        zajety = zajety or bool(self._czeka)
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)

        pozycja_jpk = self._wysylki.pozycje[0] if self._wysylki else None
        self._przycisk_wyslij.setText(
            "Zatwierdź i wyślij ("
            + (pozycja_jpk.nazwa if pozycja_jpk is not None else "JPK")
            + ")"
        )
        mozna_wyslac = (
            not zajety
            and self._stan is not None
            and self._wysylki is not None
            and self._dane_jpk is not None
            and not self._stan.braki_konfiguracji
            and not self._problemy
            and pozycja_jpk is not None
            and pozycja_jpk.mozna_wyslac
        )
        self._przycisk_wyslij.setEnabled(mozna_wyslac)
        # Odhaczenie złożenia nie zależy od blokad wysyłki: dokument
        # już poszedł do urzędu i rejestr ma to przyjąć niezależnie od
        # tego, co blokuje JPK.
        self._przycisk_odnotuj.setEnabled(not zajety)
        self._przycisk_status.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Wczytywanie…")
        else:
            self._zajetosc.ukryj()

    # --- akcje ---

    def _odnotuj_zlozenie(self) -> None:
        okres = self._pole_okres.text().strip()
        dialog = _DialogOdnotujZlozenie(okres, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        dane = dialog.dane()
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ODNOTUJ,
            polecenia.odnotuj_zlozenie,
            opis=(
                f"Odnotowanie złożenia {dane['rodzaj']} "
                f"({dane['kanal']}) z {dane['zlozono']}"
            ),
            **dane,
        )

    def _zmien_status_zlozenia(self) -> None:
        indeksy = self._tabela_zlozen.selectionModel().selectedRows()
        if not indeksy or indeksy[0].row() >= len(self._zlozenia):
            QMessageBox.warning(
                self,
                "Brak zaznaczenia",
                "Zaznacz złożenie w tabeli, którego status chcesz zmienić.",
            )
            return
        wpis = self._zlozenia[indeksy[0].row()]
        statusy = list(STATUSY)
        nowy, wybrano = QInputDialog.getItem(
            self,
            "Zmień status złożenia",
            f"Nowy status złożenia #{wpis.id} ({wpis.rodzaj}):",
            statusy,
            statusy.index(wpis.status) if wpis.status in statusy else 0,
            False,
        )
        if not wybrano or nowy == wpis.status:
            return
        odpowiedz = QMessageBox.question(
            self,
            "Zmień status złożenia",
            f"Zmienić status złożenia #{wpis.id} ({wpis.rodzaj}) z {wpis.status} na {nowy}? "
            "Wpis zostaje w rejestrze, a zmiana idzie do dziennika zdarzeń.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if odpowiedz != QMessageBox.StandardButton.Yes:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_ZMIEN_STATUS,
            polecenia.zmien_status_zlozenia,
            id_wpisu=wpis.id,
            status=nowy,
            opis=f"Zmiana statusu złożenia #{wpis.id} na {nowy}",
        )

    def _wyslij(self) -> None:
        if self._stan is None or self._dane_jpk is None:
            return
        okres = self._stan.okres
        srodowisko = srodowisko_wysylki_jpk(self._cfg)
        # Krok 5 pokazuje tą pozycję, którą usługa wyliczyła z metody JPK:
        # JPK_V7M dla podatnika miesięcznego, JPK_V7K dla kwartalnego —
        # więc i wysyłka idzie tą samą drogą. Kwartalnikowi miesięczne
        # kwoty z `_dane_jpk` kłamałyby o treści pliku: deklaracja V7K
        # niesie sumy kwartału (`_dane_kwartalu`), a miesiące 1-2 kwartału
        # samej deklaracji nie mają (art. 99 ust. 2 ustawy o VAT).
        nazwa_pozycji = self._wysylki.pozycje[0].nazwa if self._wysylki else ""
        kwartalna = nazwa_pozycji == "JPK_V7K"
        if kwartalna and self._dane_kwartalu is None:
            return
        dane_kwartalu = self._dane_kwartalu
        dane_do_wysylki = dane_kwartalu.kwartal_dane if kwartalna and dane_kwartalu is not None else self._dane_jpk
        # P_39 niesie tylko plik z deklaracją: V7M za każdy miesiąc, V7K za ostatni miesiąc kwartału. Plik za
        # miesiąc 1 albo 2 kwartału go nie potrzebuje, więc jego brak nie może blokować wysyłki.
        niesie_deklaracje = not kwartalna or (dane_kwartalu is not None and dane_kwartalu.z_deklaracja)
        if niesie_deklaracje and dane_do_wysylki.p_39_nadwyzka_z_poprzedniej is None:
            # Bez znanej nadwyżki plik się nie wygenerował, a okno potwierdzenia czyta P_39 i rzucałoby wyjątek
            # w slocie Qt. Odmowa niesie powód z programu, tak jak generator.
            QMessageBox.warning(self, "Wysyłka JPK", dane_do_wysylki.p_39_powod)
            return
        # Skrót pliku z chwili Pokaż: potwierdzenie go pokazuje, a usługa porówna z plikiem na dysku przed wysyłką.
        # Bez skrótu nie ma czego potwierdzić, więc odmowa idzie przed dialogiem, z powodem z modelu.
        pozycja = self._wysylki.pozycje[0] if self._wysylki else None
        if pozycja is None or pozycja.skrot is None:
            QMessageBox.warning(self, "Wysyłka JPK", pozycja.powod_odmowy if pozycja else "Brak pliku do wysyłki.")
            return
        skrot = pozycja.skrot
        dialog = PotwierdzenieWysylkiJPKDialog(
            okres,
            dane_do_wysylki,
            srodowisko,
            parent=self,
            forma_prawna=self._cfg.forma_prawna,
            rodzaj="JPK_V7K" if kwartalna else "JPK_V7M",
            z_deklaracja=(dane_kwartalu.z_deklaracja if kwartalna and dane_kwartalu is not None else True),
            skrot=skrot,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._etykieta_usluga_niedostepna.setText("")
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_WYSLIJ,
            potwierdzone_w_dialogu(
                self._watek,
                polecenia.wyslij_jpk_v7k if kwartalna else polecenia.wyslij_jpk_v7m,
            ),
            okres,
            opis=f"Wysyłka {'JPK_V7K' if kwartalna else 'JPK_V7M'} "
            f"za okres {okres} do bramki Ministerstwa Finansów",
            srodowisko=srodowisko,
            tryb_autoryzacji=dialog.tryb_autoryzacji(),
            client=self._http_klient_testowy,
            oczekiwany_sha256=skrot,
        )
