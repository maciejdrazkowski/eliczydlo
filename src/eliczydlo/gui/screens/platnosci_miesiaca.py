"""Ekran „Rozliczenie miesiąca — Płatności" (krok 6 z 7).

## Skąd bierze się to zadanie

`uslugi.rozliczenie.platnosci_miesiaca` (/) miała komplet testów
WŁASNEGO kontraktu, ale zero wołających poza nimi — cztery zadania
(/ samo wyliczenie, odbiorca urzędu, wykaz kodów, 
ostrzeżenie o rozjeździe nazwy urzędu) kończyły się w ślepym zaułku, bo
nikt nie zbudował drogi z okna. Ten ekran jest tą drogą — `gui.polecenia
.pobierz_platnosci_miesiaca` jedynym nowym adapterem pod niego,
tak samo jak `pobierz_wyliczenia_miesiaca`/`pobierz_wysylki_miesiaca` dla
kroków 4 i 5.

## Zakres celowo mniejszy niż cała makieta 31

Kontrakt rysuje też przyciski „Kopiuj dane przelewu",
„Zarejestruj płatność" i „Oznacz jako rozliczone". Ten ekran pokazuje
WYŁĄCZNIE odczyt — zestawienie zobowiązań, tak jak `EkranWyliczeniaMiesiaca`
(krok 4) jest czystym odczytem bez żadnej mutującej akcji poza
odświeżeniem. „Zarejestruj płatność" woła ISTNIEJĄCY
`gui.polecenia.zapisz_wplate`, ale ten adapter ma dziś inny, ustalony
dom (ekran „Podatki”, zakładka ewidencji wpłat) — dublowanie tej samej
akcji na dwóch ekranach naraz byłoby dokładnie tym rodzajem rozjazdu,
przed którym ostrzega: dwie drogi do tego samego zapisu rozjadą się
przy pierwszej zmianie jednej z nich. „Oznacz jako rozliczone" jest w
kontrakcie wprost `DO DOPISANIA` / `BRAK NA POZIOMIE SCHEMATU` — `wplata`
nie ma kolumny „rozliczona" — więc nie ma czego tu podłączyć.

## Odbiorca i rachunek — trzy stany, nie dwa (zastosowane tutaj)

Kolumna „Odbiorca" pokazuje dokładnie to, co zwraca `uslugi.podatki
.odbiorca_urzedu_skarbowego` przez `platnosci_miesiaca` — w tym,
milcząco, samo ostrzeżenie (rozjazd nazwy urzędu z wykazem), gdyby
kiedyś ten tekst zaczął nieść więcej niż samą nazwę. Ekran niczego tu
nie oblicza drugi raz i niczego nie ukrywa — pokazuje wynik warstwy
usług tak, jak przyszedł.

## Dziewięć stanów na tym ekranie

**Stan 6 (usługa zewnętrzna niedostępna) NIE DOTYCZY tego ekranu — to
sprawdzone, nie założone.** `gui.polecenia.pobierz_platnosci_miesiaca`
i cała ścieżka pod nim (`uslugi.rozliczenie.platnosci_miesiaca`,
`uslugi.podatki.odbiorca_urzedu_skarbowego`) czytają wyłącznie lokalną
bazę i stały słownik `podatki.urzedy.WYKAZ` — żadnego wywołania KSeF,
e-US ani białej listy. Nie ma tu nic, co mogłoby „nie odpowiedzieć".

**Stan 5 (Błąd odczytu) miał lukę: `_blad` nie odróżniał bieżącego
zlecenia od zaległego (brak `self._kontekst.przyjmij`, w
przeciwieństwie do `_wynik_gotowy` kawałek wyżej) i zostawiał na
ekranie WYNIK Z PRZED BŁĘDU — właściciel widziałby tabelę dla starego
okresu, myśląc, że to odpowiedź na okres, który właśnie wpisał.
Poprawione: `_blad` teraz przepuszcza zapadkę tak samo jak
`_wynik_gotowy`, czyści tabelę i pisze jawne „NIE WIADOMO" w miejsce
kwot — nie zostawia liczb, które już nie opisują tego, co jest na
ekranie."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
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
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    STAN_INFORMACJA,
    Karta,
    NakladkaZajetosci,
    PustyStan,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.rozliczenie import PlatnosciMiesiaca, ZobowiazanieDoZaplaty

_POL_PLATNOSCI = "platnosci_dane"

_KOLUMNY = (
    "Podatek / składka",
    "Kwota do zapłaty",
    "Zapłacono",
    "Termin płatności",
    "Odbiorca",
    "Rachunek / mikrorachunek",
    "Tytuł przelewu",
    "Status",
)
_INDEKS_NAZWA, _INDEKS_KWOTA, _INDEKS_ZAPLACONO, _INDEKS_TERMIN, \
    _INDEKS_ODBIORCA, _INDEKS_RACHUNEK, _INDEKS_TYTUL, _INDEKS_STATUS = range(8)

#: Etykiety PL dla `ZobowiazanieDoZaplaty.status` (`Literal["nieoplacone",
#: "czesciowo","oplacone"]`, `uslugi/rozliczenie.py`) — ekran nie pokazuje
#: nigdy surowego identyfikatora angielsko-brzmiącego bez polskiej litery.
_ETYKIETY_STATUSU = {
    "nieoplacone": "Nieopłacone",
    "czesciowo": "Częściowo opłacone",
    "oplacone": "Opłacone",
}


class EkranPlatnosciMiesiaca(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony
        )
        self._platnosci: PlatnosciMiesiaca | None = None

        self._naglowek = naglowek_ekranu("Rozliczenie miesiąca — Płatności (krok 6 z 7)")

        self._pole_okres = QLineEdit()
        self._pole_okres.setPlaceholderText("RRRR-MM")
        self._przycisk_pokaz = QPushButton("Pokaż")
        self._przycisk_pokaz.clicked.connect(self._pokaz)

        pasek_okres = QHBoxLayout()
        pasek_okres.addWidget(QLabel("Okres:"))
        pasek_okres.addWidget(self._pole_okres)
        pasek_okres.addWidget(self._przycisk_pokaz)
        pasek_okres.addStretch()

        # Stan 3 (pusty pierwotny): zdanie prowadzące do akcji od
        # pierwszej chwili, nie pusty `QLabel` nie do odróżnienia od
        # stanu 5 (błąd) — patrz `_blad` niżej.
        self._baner = QLabel("Podaj okres (RRRR-MM) i kliknij „Pokaż”.")
        self._baner.setWordWrap(True)

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        self._tabela.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tabela.verticalHeader().setVisible(False)
        naglowek = self._tabela.horizontalHeader()
        naglowek.setSectionResizeMode(_INDEKS_NAZWA, QHeaderView.ResizeMode.ResizeToContents)
        naglowek.setSectionResizeMode(_INDEKS_TYTUL, QHeaderView.ResizeMode.Stretch)
        zastosuj_wyglad_tabeli(self._tabela)

        self._etykieta_razem = QLabel("Razem do zapłaty: —")
        self._etykieta_zarejestrowano = QLabel("Zarejestrowano: —")
        self._etykieta_pozostalo = QLabel("Pozostało do rozliczenia: —")
        for etykieta in (
            self._etykieta_razem,
            self._etykieta_zarejestrowano,
            self._etykieta_pozostalo,
        ):
            etykieta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        # Karta „Płatności" (makieta `ekran-09-platnosci`) grupuje baner,
        # tabelę zobowiązań i podsumowanie pod jednym tytułem.
        self._karta_platnosci = Karta("Płatności")
        self._karta_platnosci.dodaj(self._baner)
        self._karta_platnosci.dodaj(self._tabela, 1)
        self._karta_platnosci.dodaj(self._etykieta_razem)
        self._karta_platnosci.dodaj(self._etykieta_zarejestrowano)
        self._karta_platnosci.dodaj(self._etykieta_pozostalo)

        # Stan 3 (pusty pierwotny): zanim właściciel wpisze okres i
        # naciśnie „Pokaż" ani razu, ekran wyjaśnia, co pokaże, zamiast
        # gołej karty bez treści.
        self._pusty_stan = PustyStan(
            STAN_INFORMACJA,
            "pusty-dokumenty",
            "Pierwsze uruchomienie",
            "Brak danych na ekranie „Płatności”.",
            "To nie jest pusta tabela. Wpisz okres (RRRR-MM) powyżej i "
            "naciśnij „Pokaż”, żeby zobaczyć kwoty do zapłaty za okres z "
            "terminami i rachunkami.",
        )
        przycisk_pusty_cta = QPushButton("Wpisz okres, aby zacząć")
        przycisk_pusty_cta.clicked.connect(self._pole_okres.setFocus)
        self._pusty_stan.dodaj_przycisk(przycisk_pusty_cta, glowny=True)

        uklad = QVBoxLayout(self)
        uklad.addWidget(self._naglowek)
        uklad.addLayout(pasek_okres)
        uklad.addWidget(self._pusty_stan)
        uklad.addWidget(self._karta_platnosci, 1)
        uklad.addStretch()

        # Zasłona zajętości — patrz uzasadnienie w
        # `kontrola_miesiaca.py`, ten sam wzorzec.
        self._zajetosc = NakladkaZajetosci(self)

        self._pokazano_wyniki(False)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        router.zarejestruj(_POL_PLATNOSCI, self._blad)

    def _pokazano_wyniki(self, pokazano: bool) -> None:
        self._pusty_stan.setVisible(not pokazano)
        self._karta_platnosci.setVisible(pokazano)

    # --- pobieranie danych ---

    def _okres(self) -> str | None:
        okres = self._pole_okres.text().strip()
        if not okres:
            QMessageBox.warning(self, "Brak danych", "Podaj okres (RRRR-MM).")
            return None
        return okres

    def _pokaz(self) -> None:
        okres = self._okres()
        if okres is None:
            return
        self._pokazano_wyniki(True)
        self._ustaw_zajety(True)
        # Stan 1 (Ładowanie): zdanie widoczne w czasie oczekiwania na
        # wątek roboczy — inaczej ekran w trakcie ładowania wygląda tak
        # samo jak zaraz po błędzie albo przed pierwszym wpisaniem okresu.
        self._baner.setText(f"Wczytywanie płatności za {okres}…")
        self._kontekst.wyslij(
            self._watek, _POL_PLATNOSCI, polecenia.pobierz_platnosci_miesiaca, okres
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Pułapka (`tests/test_gui_dokumenty.py`): NIE pisać tu
        # zdania „Brak zobowiązań" — to twierdziłoby „sprawdzone i
        # puste" o danych, które jeszcze nie przyszły dla nowego
        # podmiotu. Ten sam neutralny tekst co przy starcie ekranu.
        self._platnosci = None
        self._baner.setText("Podaj okres (RRRR-MM) i kliknij „Pokaż”.")
        self._tabela.setRowCount(0)
        self._etykieta_razem.setText("Razem do zapłaty: —")
        self._etykieta_zarejestrowano.setText("Zarejestrowano: —")
        self._etykieta_pozostalo.setText("Pozostało do rozliczenia: —")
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
        if id_polecenia == _POL_PLATNOSCI:
            self._ustaw_zajety(False)
            self._pokaz_platnosci(wynik)  # type: ignore[arg-type]

    def _pokaz_platnosci(self, platnosci: PlatnosciMiesiaca) -> None:
        self._platnosci = platnosci
        self._wypelnij_tabele(platnosci.pozycje)
        self._etykieta_razem.setText(f"Razem do zapłaty: {platnosci.razem_tekst}")
        self._etykieta_zarejestrowano.setText(f"Zarejestrowano: {platnosci.zarejestrowano_tekst}")
        self._etykieta_pozostalo.setText(
            f"Pozostało do rozliczenia: {platnosci.pozostalo_tekst}"
        )

        if not platnosci.pozycje:
            self._baner.setText(f"Brak zobowiązań za {platnosci.okres}.")
        elif platnosci.zablokowane:
            self._baner.setText(
                "Płatności są zablokowane do czasu akceptacji wysyłek: "
                f"{platnosci.powod_blokady}. Wpłatę mimo to wolno zarejestrować i "
                "zaksięgować już teraz (ekran „Podatki”)."
            )
        else:
            self._baner.setText(f"Zobowiązania za {platnosci.okres}.")
        self._ustaw_stan_przyciskow()

    def _wypelnij_tabele(self, pozycje: tuple[ZobowiazanieDoZaplaty, ...]) -> None:
        self._tabela.setRowCount(len(pozycje))
        for wiersz, pozycja in enumerate(pozycje):
            self._tabela.setItem(wiersz, _INDEKS_NAZWA, QTableWidgetItem(pozycja.nazwa))
            self._tabela.setItem(wiersz, _INDEKS_KWOTA, QTableWidgetItem(pozycja.kwota_tekst))
            self._tabela.setItem(
                wiersz, _INDEKS_ZAPLACONO, QTableWidgetItem(pozycja.zaplacono_tekst)
            )
            self._tabela.setItem(wiersz, _INDEKS_TERMIN, QTableWidgetItem(pozycja.termin))
            self._tabela.setItem(
                wiersz, _INDEKS_ODBIORCA, QTableWidgetItem(pozycja.odbiorca or "—")
            )
            self._tabela.setItem(
                wiersz, _INDEKS_RACHUNEK, QTableWidgetItem(pozycja.rachunek or "—")
            )
            self._tabela.setItem(wiersz, _INDEKS_TYTUL, QTableWidgetItem(pozycja.tytul_przelewu))
            self._tabela.setItem(
                wiersz,
                _INDEKS_STATUS,
                QTableWidgetItem(_ETYKIETY_STATUSU.get(pozycja.status, pozycja.status)),
            )

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Zapadka (`_wynik_gotowy` wyżej ma tę samą): błąd zaległego
        # zlecenia sprzed przełączenia podmiotu nie ma prawa nadpisać
        # ekranu ani pokazać okna komunikatu — dotyczyłby podmiotu, który
        # właściciel już opuścił.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        # Stan 5: dane
        # NIEZNANE, nie „brak zobowiązań". Bez tego czyszczenia tabela i
        # etykiety zostawały z WYNIKIEM POPRZEDNIEGO okresu — właściciel
        # widziałby liczby, które nie opisują okresu właśnie wpisanego.
        self._platnosci = None
        self._tabela.setRowCount(0)
        self._baner.setText(
            "Błąd — nie udało się wczytać płatności za ten okres. Treść błędu: "
            "patrz okno komunikatu. Zmień okres albo spróbuj ponownie."
        )
        for etykieta, naglowek in (
            (self._etykieta_razem, "Razem do zapłaty"),
            (self._etykieta_zarejestrowano, "Zarejestrowano"),
            (self._etykieta_pozostalo, "Pozostało do rozliczenia"),
        ):
            etykieta.setText(f"{naglowek}: NIE WIADOMO — błąd wczytywania.")
        pokaz_blad_domenowy(self, wyjatek)

    # --- stan przycisków ---

    def _ustaw_stan_przyciskow(self, zajety: bool = False) -> None:
        self._przycisk_pokaz.setEnabled(not zajety)
        self._pole_okres.setEnabled(not zajety)

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._ustaw_stan_przyciskow(zajety)
        if zajety:
            self._zajetosc.pokaz("Wczytywanie…")
        else:
            self._zajetosc.ukryj()
