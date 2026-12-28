"""Ekran „Rozliczenie miesiąca — Płatności" (krok 6 z 7).

## Skąd dane

`uslugi.rozliczenie.platnosci_miesiaca` (samo wyliczenie, odbiorca
urzędu, wykaz kodów, ostrzeżenie o rozjeździe nazwy urzędu) jest
wołana przez `gui.polecenia.pobierz_platnosci_miesiaca_z_kodem` (odczyt
z powodami braku kodu QR), tak samo jak `pobierz_wyliczenia_miesiaca`
/`pobierz_wysylki_miesiaca` dla kroków 4 i 5.

## Odczyt plus jedna akcja: „Kod QR" w wierszu

Ekran nie ma przycisków „Kopiuj dane przelewu",
„Zarejestruj płatność" ani „Oznacz jako rozliczone". Poza przyciskiem
„Kod QR" (niżej) ten ekran pokazuje WYŁĄCZNIE odczyt — zestawienie
zobowiązań, tak jak `EkranWyliczeniaMiesiaca` (krok 4) jest czystym
odczytem bez żadnej mutującej akcji poza odświeżeniem. „Zarejestruj płatność" woła ISTNIEJĄCY
`gui.polecenia.zapisz_wplate`, ale ten adapter ma dziś inny, ustalony
dom (ekran „Podatki”, zakładka ewidencji wpłat) — dublowanie tej samej
akcji na dwóch ekranach naraz byłoby rozjazdem:
dwie drogi do tego samego zapisu rozjadą się
przy pierwszej zmianie jednej z nich. „Oznacz jako rozliczone" nie ma
oparcia w schemacie — `wplata`
nie ma kolumny „rozliczona" — więc nie ma czego tu podłączyć.

Przycisk „Kod QR” w ostatniej kolumnie woła TEN SAM adapter co strona
(`klienci.polecenia.zapisz_kod_qr_przelewu`), a CLI (`podatki
qr-przelew`) funkcję `uslugi.przelew_qr.generuj` wprost: plik w
`20_BIEZACE/<rok>/przelewy/`, wpis
`qr_przelew_zapisany` w dzienniku zdarzeń i tekst wyniku
(`uslugi.przelew_qr.opis_wyniku`) są te same niezależnie od powłoki.
Ekran podaje tylko okres z pola i rodzaj pozycji z klikniętego wiersza.
Tam, gdzie kodu nie ma (brak rachunku składkowego, kwota wyrównana, składki
społeczne właściciela), komórka pokazuje krótkie „Brak kodu” zamiast przycisku,
a pełny powód stoi pod tabelą, z nazwą pozycji; powód daje
`klienci.polecenia.pobierz_platnosci_miesiaca_z_kodem`, ta sama odmowa co zapis.
Podgląd to dialog z obrazem zapisanego pliku; w trybie zdalnym plik leży
na serwerze, więc obraz przychodzi przez `PobieraczPlikow` (katalog
podręczny), a ścieżka w tekście dostaje dopisek „na serwerze”
(`opis_pliku`). Odmowa domeny (kwota wyrównana, brak rachunku
składkowego ZUS) NIE czyści tabeli — obsługuje ją `_blad_kodu_qr`, nie
ogólny `_blad`, bo odczyt kroku 6 na ekranie pozostaje aktualny.

## Odbiorca i rachunek — trzy stany, nie dwa (zastosowane tutaj)

Kolumna „Odbiorca" pokazuje dokładnie to, co zwraca `uslugi.podatki
.odbiorca_urzedu_skarbowego` przez `platnosci_miesiaca` — w tym,
milcząco, samo ostrzeżenie (rozjazd nazwy urzędu z wykazem), gdyby
kiedyś ten tekst zaczął nieść więcej niż samą nazwę. Ekran niczego tu
nie oblicza drugi raz i niczego nie ukrywa — pokazuje wynik warstwy
usług tak, jak przyszedł.

## Dziewięć stanów na tym ekranie

**Stan 6 (usługa zewnętrzna niedostępna) NIE DOTYCZY tego ekranu — to
sprawdzone, nie założone.** `gui.polecenia.pobierz_platnosci_miesiaca_z_kodem`
i cała ścieżka pod nim (`uslugi.rozliczenie.platnosci_miesiaca`,
`uslugi.podatki.odbiorca_urzedu_skarbowego`) czytają wyłącznie bazę podmiotu
i stały słownik `podatki.urzedy.WYKAZ` — żadnego wywołania KSeF, e-US ani białej
listy. W trybie zdalnym ten odczyt liczy serwer (`ODCZYTY_SERWERA`, bo XML
faktur leży na serwerze), a brak łączności z serwerem to baner, nie okno
błędu (`_blad`). Nie ma tu nic, co mogłoby „nie odpowiedzieć".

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

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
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
from eliczydlo.core.kwoty import formatuj_kwote
from eliczydlo.gui import polecenia
from eliczydlo.gui.bez_polaczenia import BannerBezPolaczenia
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.pliki_zdalne import PobieraczPlikow, opis_pliku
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
from eliczydlo.uslugi import przelew_qr as uslugi_przelew_qr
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
    "Kod QR",
)
_INDEKS_NAZWA, _INDEKS_KWOTA, _INDEKS_ZAPLACONO, _INDEKS_TERMIN, \
    _INDEKS_ODBIORCA, _INDEKS_RACHUNEK, _INDEKS_TYTUL, _INDEKS_STATUS = range(8)
_INDEKS_KOD_QR = 8
#: Krótki napis w komórce „Kod QR”, gdy kodu nie ma; pełny powód stoi pod tabelą.
_TEKST_BRAK_KODU = "Brak kodu"

#: Pole zlecenia generowania kodu QR — osobne od `_POL_PLATNOSCI`, bo
#: odmowa kodu NIE czyści tabeli zobowiązań (patrz `_blad_kodu_qr` niżej).
_POL_KOD_QR = "platnosci_kod_qr"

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
        # Przyciski „Kod QR" bieżącej tabeli: wyłączone na czas zlecenia,
        # żeby dwuklik nie wystawił dwóch przelewów o tej samej treści.
        self._przyciski_qr: list[QPushButton] = []
        # Tryb zdalny: plik kodu leży na serwerze, obraz do podglądu
        # przychodzi przez pobieracz do katalogu podręcznego.
        self._pobieracz = PobieraczPlikow(self._watek, self) if self._watek.tryb_zdalny else None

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

        # Pełne powody braku kodu, pod tabelą: zawijane i do zaznaczenia, bo komórka mieści
        # tylko „Brak kodu”. Chowana, gdy żadnego powodu nie ma (`_pokaz_powody_qr`).
        self._powody_qr = QLabel()
        self._powody_qr.setWordWrap(True)
        self._powody_qr.setTextFormat(Qt.TextFormat.PlainText)
        self._powody_qr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._powody_qr.hide()

        self._etykieta_razem = QLabel("Razem do zapłaty: —")
        self._etykieta_zarejestrowano = QLabel("Zarejestrowano: —")
        self._etykieta_pozostalo = QLabel("Pozostało do rozliczenia: —")
        for etykieta in (
            self._etykieta_razem,
            self._etykieta_zarejestrowano,
            self._etykieta_pozostalo,
        ):
            etykieta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        # Karta „Płatności" grupuje baner,
        # tabelę zobowiązań i podsumowanie pod jednym tytułem.
        self._karta_platnosci = Karta("Płatności")
        self._karta_platnosci.dodaj(self._baner)
        self._karta_platnosci.dodaj(self._tabela, 1)
        self._karta_platnosci.dodaj(self._powody_qr)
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

        self._banner_polaczenia = BannerBezPolaczenia(
            "Przywróć połączenie i wskaż okres ponownie, a płatności wrócą z serwera.",
            parent=self,
        )

        # Ekran wyższy niż okno przewija się w pionie: pole zawijanego powodu nie może rozpychać okna 1180 x 820.
        uklad = uklad_przewijany(self)
        uklad.addWidget(self._naglowek)
        uklad.addWidget(self._banner_polaczenia)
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
        router.zarejestruj(_POL_KOD_QR, self._blad_kodu_qr)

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
        self._ustaw_zajety(True)
        # Stan 1 (Ładowanie): zdanie widoczne w czasie oczekiwania na
        # wątek roboczy — inaczej ekran w trakcie ładowania wygląda tak
        # samo jak zaraz po błędzie albo przed pierwszym wpisaniem okresu.
        self._baner.setText(f"Wczytywanie płatności za {okres}…")
        self._kontekst.wyslij(
            self._watek, _POL_PLATNOSCI, polecenia.pobierz_platnosci_miesiaca_z_kodem, okres
        )

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # Pułapka (`tests/test_gui_dokumenty.py`): NIE pisać tu
        # zdania „Brak zobowiązań" — to twierdziłoby „sprawdzone i
        # puste" o danych, które jeszcze nie przyszły dla nowego
        # podmiotu. Ten sam neutralny tekst co przy starcie ekranu.
        self._platnosci = None
        self._baner.setText("Podaj okres (RRRR-MM) i kliknij „Pokaż”.")
        self._wyczysc_tabele()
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
            self._banner_polaczenia.hide()
            self._ustaw_zajety(False)
            self._pokaz_platnosci(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_KOD_QR:
            self._pokaz_kod_qr(wynik)  # type: ignore[arg-type]

    def _pokaz_platnosci(self, wynik: tuple[PlatnosciMiesiaca, dict[str, str]]) -> None:
        platnosci, powody = wynik
        self._platnosci = platnosci
        self._wypelnij_tabele(platnosci.pozycje, powody)
        self._etykieta_razem.setText(f"Razem do zapłaty: {platnosci.razem_tekst}")
        self._etykieta_zarejestrowano.setText(f"Zarejestrowano: {platnosci.zarejestrowano_tekst}")
        self._etykieta_pozostalo.setText(
            f"Pozostało do rozliczenia: {platnosci.pozostalo_tekst}"
        )

        if not platnosci.pozycje:
            baner = f"Brak zobowiązań za {platnosci.okres}."
        elif platnosci.zablokowane:
            baner = (
                "Płatności są zablokowane do czasu akceptacji wysyłek: "
                f"{platnosci.powod_blokady}. Wpłatę mimo to wolno zarejestrować i "
                "zaksięgować już teraz (ekran „Podatki”)."
            )
        else:
            baner = f"Zobowiązania za {platnosci.okres}."
        # Wiersz informacyjny kwartalnika (nie zobowiązanie) idzie za banerem.
        self._baner.setText(" ".join((baner, *platnosci.informacje)))
        self._ustaw_stan_przyciskow()

    def _wypelnij_tabele(
        self, pozycje: tuple[ZobowiazanieDoZaplaty, ...], powody: dict[str, str]
    ) -> None:
        # Tabela zaczyna od zera, nie od poprzednich wierszy: przy tej samej liczbie wierszy Qt zostawia
        # komórki poprzedniego wyniku, więc przycisk i powód z innego okresu wisiałyby w odzyskanym wierszu.
        self._wyczysc_tabele()
        self._tabela.setRowCount(len(pozycje))
        wiersze_powodow: list[str] = []
        for wiersz, pozycja in enumerate(pozycje):
            self._tabela.setItem(wiersz, _INDEKS_NAZWA, QTableWidgetItem(pozycja.nazwa))
            # Kolumna niesie resztę po wpłatach, tak jak strona i kod QR (`ZobowiazanieDoZaplaty.pozostalo`).
            kwota = pozycja.kwota_tekst if pozycja.pozostalo is None else f"{formatuj_kwote(pozycja.pozostalo)} zł"
            self._tabela.setItem(wiersz, _INDEKS_KWOTA, QTableWidgetItem(kwota))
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
            powod = powody.get(pozycja.rodzaj, "")
            if powod:
                # Bez kodu komórka niesie krótki napis, a pełny powód — ten sam tekst, który odmawia `generuj` —
                # idzie pod tabelę i do podpowiedzi komórki.
                powod_komorki = QTableWidgetItem(_TEKST_BRAK_KODU)
                powod_komorki.setToolTip(powod)
                self._tabela.setItem(wiersz, _INDEKS_KOD_QR, powod_komorki)
                wiersze_powodow.append(f"{pozycja.nazwa}: {powod}")
                continue
            # `setCellWidget`, nie `QTableWidgetItem` — jedyny sposób
            # osadzenia przycisku w wierszu tabeli (wzorzec ekranu
            # „Podatki", „Pokaż źródła ›"). Zamknięcie przechwytuje rodzaj
            # POZYCJI, nie numer wiersza: tabela przebudowuje się przy
            # każdym „Pokaż".
            przycisk_qr = QPushButton("Kod QR…", self._tabela)
            przycisk_qr.clicked.connect(
                lambda _checked=False, r=pozycja.rodzaj: self._zapisz_kod_qr(r)
            )
            self._tabela.setCellWidget(wiersz, _INDEKS_KOD_QR, przycisk_qr)
            self._przyciski_qr.append(przycisk_qr)
        self._pokaz_powody_qr(wiersze_powodow)

    def _wyczysc_tabele(self) -> None:
        self._przyciski_qr.clear()
        self._tabela.setRowCount(0)
        self._pokaz_powody_qr([])

    def _pokaz_powody_qr(self, wiersze: list[str]) -> None:
        self._powody_qr.setText("\n".join(wiersze))
        self._powody_qr.setVisible(bool(wiersze))

    # --- kod QR przelewu ---------------------------------------------------

    def _zapisz_kod_qr(self, rodzaj_pozycji: str) -> None:
        """Przycisk „Kod QR” wiersza: ten sam adapter co strona (CLI idzie
        wprost do `uslugi.przelew_qr.generuj`).
        `rodzaj_pozycji` pochodzi z klikniętej pozycji kroku 6; okres — z
        tego samego pola, z którego wczytano tabelę."""
        if self._platnosci is None:
            return
        self._ustaw_przyciski_qr(False)
        self._kontekst.wyslij(
            self._watek,
            _POL_KOD_QR,
            polecenia.zapisz_kod_qr_przelewu,
            self._platnosci.okres,
            rodzaj_pozycji,
        )

    def _ustaw_przyciski_qr(self, aktywne: bool) -> None:
        for przycisk in self._przyciski_qr:
            przycisk.setEnabled(aktywne)

    def _pokaz_kod_qr(self, wynik: uslugi_przelew_qr.KodPrzelewu) -> None:
        """Podgląd zapisanego kodu. Na lokalnej bazie obraz czyta plik z
        dysku; w trybie zdalnym plik leży na serwerze, więc najpierw
        pobranie do katalogu podręcznego, potem dialog z lokalną kopią."""
        self._ustaw_przyciski_qr(True)
        if self._pobieracz is None:
            _KodQRDialog(wynik, tryb_zdalny=False, parent=self).exec()
            return
        self._pobieracz.pobierz(
            wynik.sciezka,
            lambda lokalna: _KodQRDialog(
                wynik, tryb_zdalny=True, parent=self, obraz=lokalna
            ).exec(),
        )

    def _blad_kodu_qr(self, id_polecenia: object, wyjatek: BaseException) -> None:
        # Zapadka jak wszędzie: odmowa zaległego zlecenia sprzed przełączenia
        # podmiotu nie dotyka ekranu. Poza tym TYLKO włączenie przycisków i
        # komunikat — tabela zobowiązań pozostaje, bo odczyt kroku 6 jest
        # nadal aktualny (odmowa dotyczy jednej pozycji, nie widoku).
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_przyciski_qr(True)
        pokaz_blad_domenowy(self, wyjatek)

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
        self._wyczysc_tabele()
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
        # Odczyt płatności bez połączenia to baner, nie okno błędu. Dane są już oznaczone jako nieznane.
        if id_polecenia == _POL_PLATNOSCI and self._banner_polaczenia.pokaz_gdy_brak_polaczenia(wyjatek):
            return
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


class _KodQRDialog(QDialog):
    """Podgląd zapisanego kodu QR przelewu: obraz PNG z pliku, który zapisał
    wspólny adapter (`uslugi.przelew_qr.generuj` przez
    `klienci.polecenia.zapisz_kod_qr_przelewu`), i ten sam tekst wyniku co
    CLI i strona. Nic tu nie jest liczone: `KodPrzelewu` przychodzi gotowy
    z wątku roboczego, obraz — z dysku (albo z katalogu podręcznego, gdy
    plik zapisał serwer: `tryb_zdalny`, `obraz` to wtedy lokalna kopia)."""

    def __init__(
        self,
        wynik: uslugi_przelew_qr.KodPrzelewu,
        *,
        tryb_zdalny: bool,
        parent: QWidget | None = None,
        obraz: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Kod QR przelewu — {wynik.nazwa}, {wynik.okres}")
        uklad = QVBoxLayout(self)

        etykieta_obraz = QLabel(self)
        piksmapa = QPixmap()
        if piksmapa.loadFromData((obraz if obraz is not None else wynik.sciezka).read_bytes()):
            etykieta_obraz.setPixmap(piksmapa)
        else:
            # Plik był chwilę wcześniej zapisany przez tę samą transakcję,
            # która zwróciła wynik; brak obrazu nie ukradnie danych — tekst
            # niżej niesie ścieżkę, odbiorcę i kwotę do ręcznego przelewu.
            etykieta_obraz.setText("Nie udało się wczytać obrazu kodu.")
        etykieta_obraz.setAlignment(Qt.AlignmentFlag.AlignCenter)
        uklad.addWidget(etykieta_obraz)

        tekst = QLabel(uslugi_przelew_qr.opis_wyniku(wynik).replace(
            f"Zapisano: {wynik.sciezka}",
            f"Zapisano: {opis_pliku(wynik.sciezka, tryb_zdalny=tryb_zdalny)}",
        ), self)
        tekst.setWordWrap(True)
        tekst.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        uklad.addWidget(tekst)

        przyciski = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        przyciski.button(QDialogButtonBox.StandardButton.Ok).setText("Zamknij")
        przyciski.accepted.connect(self.accept)
        uklad.addWidget(przyciski)
