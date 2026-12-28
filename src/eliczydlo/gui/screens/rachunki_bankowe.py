"""Ekran „Kartoteki > Rachunki bankowe".
Warstwa usług istniała wcześniej
(`uslugi.bank.dodaj_rachunek`/`ustaw_rachunek_domyslny`/
`dezaktywuj_rachunek`/`wiersze_rachunkow`), CLI
(`bank rachunek dodaj/ustaw-domyslny/lista/dezaktywuj`), ale do dziś
żadna z tych czterech funkcji nie miała wołającego z okna.

## Dlaczego to boli, nie tylko brakuje

Od `faktury.wystaw.wystaw` odmawia KAŻDEJ faktury sprzedaży, jeśli
kartoteka `rachunek_bankowy` nie ma dokładnie jednego wiersza
`wlasciciel_typ='wlasny', aktywny=1, domyslny=1` naraz
(`FakturyError`, kod `faktury.brak_domyslnego_rachunku`). Właściciel pracujący w oknie trafiał na
tę odmowę bez sposobu, żeby ją zdjąć z okna — komunikat błędu sam
wskazywał na linię poleceń (`faktury/wystaw.py`). Ten ekran domyka tę lukę.

## Zakres

Rozbudowana wersja ekranu miałaby filtr właściciela, paginację i panel „Pokaż historię
weryfikacji" dla rachunków kontrahentów. Panel historii weryfikacji już
istnieje — na ekranie „Kontrahenci" (
`polecenia.pobierz_historie_weryfikacji_rachunku`), nie tutaj.
Filtr właściciela i paginacja zostają DO
DOPISANIA — z kilkunastoma wierszami kartoteki dziś nie są jeszcze
potrzebne, żeby ekran był użyteczny, nie budowane
na wyrost.

„+ Dodaj rachunek…" zakłada WYŁĄCZNIE `wlasciciel_typ='wlasny'` — ta
sama decyzja, którą CLI podjęło w `_polecenie_bank_rachunek_dodaj`,
`__main__.py`: rachunki kontrahentów rodzą się z importu wyciągu i
sprawdzenia białej listy, nie z ręcznego wpisania z tego ekranu.

## Trzy wymagania 

(a) „Ustaw jako domyślny" jest mutacją, której SKUTEK OPUSZCZA ten
ekran — zmienia rachunek drukowany na kolejnej wystawianej fakturze
sprzedaży (`faktury.wystaw._rachunek_wlasny_domyslny`). Okno
potwierdzenia po udanej zmianie mówi to wprost (`_wynik_gotowy`,
gałąź `_POL_USTAW_DOMYSLNY`), nie tylko odświeża wiersz.

(b) Dezaktywacja rachunku domyślnego wpada w ten sam CHECK, który 
dowiodło wprost (`test_domyslny_ale_nieaktywny_jest_odrzucany_juz_przez_
schemat`, migracja 0026: `domyslny=0 OR aktywny=1`) —
`bank.rachunki.dezaktywuj_rachunek` odmawia CZYTELNYM
`BankError` (kod `bank.rachunek_bankowy`) PRZED CHECK-iem schematu. Ekran wyłącza przycisk
„Dezaktywuj…" PRZED kliknięciem dla wiersza domyślnego, z tooltipem
tłumaczącym dlaczego (`_selekcja_zmieniona` — dokładnie ten sam wzorzec
co „Zbądź" w `srodki_trwale.py`: „bramka widoczna PRZED kliknięciem jest
tańsza niż okno błędu po nim") — wyjątek domenowy
zostaje drugą linią obrony, nie jedyną.

(c) Stan pusty jest tym, w którym właściciel faktycznie utknął: zdanie
pod tabelą (`_werdykt`) mówi wprost, że bez rachunku żadna faktura
sprzedaży się nie wystawi, i co to naprawia. To zdanie NIE jest
warunkowane samą pustą tabelą — rachunek kontrahenta bez ŻADNEGO
własnego domyślnego zostawia tabelę niepustą, a bramkę dalej
zamkniętą, więc `_warunek_gotowosci_do_faktury` sprawdza dokładnie ten
sam predykat co `faktury.wystaw._rachunek_wlasny_domyslny` (`wlasciciel_
typ='wlasny' AND aktywny AND domyslny`), nie `len(wiersze) == 0`.

## Pułapka przy przełączeniu podmiotu (ta sama rodzina co `dokumenty.py`)

`_werdykt`/tabela są czyszczone WPROST w `_podmiot_zmieniony`, nie
tylko przez to, że odpowiedź na starą rewizję zostanie odrzucona przez
`kontekst.przyjmij`. Metoda renderująca (`_pokaz_dane`) pisze zdanie
„brak..." tylko wtedy, gdy PRAWDZIWA (możliwe, że pusta) odpowiedź już
przyszła i została przyjęta — inaczej ekran przez chwilę po przełączeniu
podmiotu twierdziłby „potwierdzony brak" o danych, które jeszcze nie
dotarły (dokładnie pułapka nazwana w dla `gui/screens/dokumenty.py`)."""

from __future__ import annotations

import re

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eliczydlo.core.config import Konfiguracja
from eliczydlo.gui import polecenia, styl
from eliczydlo.gui.dialogi import PowlokaEkranu, pokaz_blad_domenowy
from eliczydlo.gui.powloka import (
    Karta,
    KafelekLiczby,
    NakladkaZajetosci,
    PanelSzczegolow,
    PustyStan,
    STAN_INFORMACJA,
    STAN_NIEZNANY,
    naglowek_ekranu,
    zastosuj_wyglad_tabeli,
)
from eliczydlo.gui.watek_bazy import WatekBazy
from eliczydlo.uslugi.bank import WierszRachunku

_POL_LISTA = "rachunki_bankowe_lista"
_POL_DODAJ = "rachunki_bankowe_dodaj"
_POL_USTAW_DOMYSLNY = "rachunki_bankowe_ustaw_domyslny"
_POL_DEZAKTYWUJ = "rachunki_bankowe_dezaktywuj"
_POL_USTAW_WALUTE = "rachunki_bankowe_ustaw_walute"
_POL_USTAW_VAT = "rachunki_bankowe_ustaw_vat"

_KOLUMNY = (
    "Właściciel",
    "Typ",
    "IBAN",
    "Bank",
    "Waluta",
    "Źródło",
    "Biała lista VAT",
    "Status",
    "Domyślny",
)

_ETYKIETY_TYPU: dict[str, str] = {"wlasny": "Własny", "kontrahent": "Kontrahent"}
_ETYKIETY_ZRODLA: dict[str, str] = {
    "recznie": "Ręczne",
    "import_z_banku": "Import z wyciągu",
    "biala_lista": "Biała lista VAT",
}
_ETYKIETY_STANU_RACHUNKU: dict[str, str] = {
    "zweryfikowany": "Zweryfikowany",
    "poza_weryfikacja": "Poza wykazem",
    "niesprawdzony": "Niesprawdzony",
}


def _etykieta(mapa: dict[str, str], klucz: str) -> str:
    return mapa.get(klucz, klucz)


# Kafelek KPI współdzielony
#: — była tu prywatna kopia, patrz `screens/kontrahenci.py` dla tego
#: samego usunięcia i uzasadnienia.


def _owin(uklad: QHBoxLayout) -> QWidget:
    """Owija poziomy pasek kontrolek w `QWidget`, żeby dało się go dodać
    do `Karta.dodaj` — patrz `screens/kontrahenci._owin`, ten sam powód."""
    pojemnik = QWidget()
    pojemnik.setLayout(uklad)
    return pojemnik


class _DodajRachunekDialog(QDialog):
    """Formularz „+ Dodaj rachunek…" — pięć pól, dokładnie ta sama
    kolekcja co CLI `bank rachunek dodaj --nazwa --iban --bank --waluta
    --domyslny` (`__main__.py`, argparse). `wlasciciel_typ` NIE jest
    tu polem — na stałe `'wlasny'`, patrz docstring modułu."""

    def __init__(self, domyslna_nazwa: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dodaj rachunek bankowy")

        self._nazwa = QLineEdit(domyslna_nazwa)
        self._iban = QLineEdit()
        self._iban.setPlaceholderText("PL00000000000000000000000000")
        self._bank = QLineEdit()
        self._bank.setPlaceholderText("opcjonalnie")
        self._waluta = QLineEdit()
        self._waluta.setPlaceholderText("kod ISO 4217, np. PLN albo EUR")
        self._domyslny = QCheckBox("Ustaw od razu jako rachunek domyślny")

        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Nazwa właściciela:", self._nazwa)
        uklad_formularza.addRow("IBAN:", self._iban)
        uklad_formularza.addRow("Nazwa banku:", self._bank)
        uklad_formularza.addRow("Waluta:", self._waluta)
        uklad_formularza.addRow("", self._domyslny)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        # Walidacja tutaj jest WYŁĄCZNIE „niepuste" — sumę kontrolną
        # IBAN (ISO 7064 MOD 97-10) sprawdza dopiero `bank.rachunki.
        # waliduj_iban` po stronie usług; ekran łapie odmowę jak każdy
        # inny błąd domenowy (`router_bledow`/`pokaz_blad_domenowy`),
        # zamiast duplikować sumę kontrolną w dwóch miejscach.
        brakujace = []
        if not self._nazwa.text().strip():
            brakujace.append("nazwa właściciela")
        if not self._iban.text().strip():
            brakujace.append("IBAN")
        # Waluty program nie zgaduje (brak domyślnego PLN), a usługa przyjmuje wyłącznie trzy wielkie litery.
        if not re.fullmatch(r"[A-Z]{3}", self._waluta.text().strip()):
            brakujace.append("walutę (trzy wielkie litery, np. PLN)")
        if brakujace:
            QMessageBox.warning(
                self, "Brak danych", "Uzupełnij: " + ", ".join(brakujace) + "."
            )
            return
        self.accept()

    def nazwa(self) -> str:
        return self._nazwa.text().strip()

    def iban(self) -> str:
        return self._iban.text().strip()

    def bank(self) -> str | None:
        tekst = self._bank.text().strip()
        return tekst or None

    def waluta(self) -> str:
        return self._waluta.text().strip()

    def domyslny(self) -> bool:
        return self._domyslny.isChecked()


class _PowodDezaktywacjiDialog(QDialog):
    """Jedno pole obowiązkowe — `bank.rachunki.dezaktywuj_rachunek`
    odmawia pustego powodu (ten sam wymóg co CLI `bank rachunek
    dezaktywuj --powod`)."""

    def __init__(self, iban: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Dezaktywuj rachunek")

        etykieta_info = QLabel(f"Rachunek {iban} zostaje WYCOFANY Z UŻYCIA, nie usunięty.")
        etykieta_info.setWordWrap(True)

        self._powod = QLineEdit()
        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Powód:", self._powod)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self._sprobuj_zaakceptowac)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def _sprobuj_zaakceptowac(self) -> None:
        if not self._powod.text().strip():
            QMessageBox.warning(self, "Brak danych", "Podaj powód dezaktywacji.")
            return
        self.accept()

    def powod(self) -> str:
        return self._powod.text().strip()


class _UstawWaluteDialog(QDialog):
    """Jedno pole bez wartości domyślnej: `bank.rachunki.ustaw_walute_rachunku` odmawia
    pustej waluty, nieznanego kodu i rachunku, który walutę już ma (ten sam wymóg co CLI
    `bank rachunek ustaw-walute --waluta`). Odmowę pokazuje okno domeny, nie ten dialog."""

    def __init__(self, iban: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ustaw walutę rachunku")

        etykieta_info = QLabel(
            f"Rachunek {iban} nie ma waluty. Wyciąg CSV jej nie podaje, więc wpisz ją ręcznie."
        )
        etykieta_info.setWordWrap(True)

        self._waluta = QLineEdit()
        self._waluta.setPlaceholderText("kod ISO 4217, np. PLN albo EUR")
        uklad_formularza = QFormLayout()
        uklad_formularza.addRow("Waluta:", self._waluta)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addLayout(uklad_formularza)
        uklad.addWidget(przyciski)

    def waluta(self) -> str:
        return self._waluta.text().strip()


class _UstawFlageVatDialog(QDialog):
    """Jedno pole: flaga rachunku VAT (art. 108b). Odmowę usługi (np. rachunek obcy albo nieaktywny) pokazuje okno
    domeny po wysłaniu, nie ten dialog, tak samo jak CLI `bank rachunek ustaw-vat`."""

    def __init__(self, iban: str, obecna: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rachunek VAT")

        etykieta_info = QLabel(
            f"Rachunek {iban}: wpłaty, zapłaty i zwroty z wyciągu z rachunku VAT księguje się na konto 131, a z pozostałych na 130. Odznaczenie nie zmienia konta rachunku wskazanego we wniosku o przekazanie środków z rachunku VAT."
        )
        etykieta_info.setWordWrap(True)

        self._flaga = QCheckBox("To jest rachunek VAT (art. 108b ustawy o VAT)")
        self._flaga.setChecked(obecna)

        przyciski = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        przyciski.accepted.connect(self.accept)
        przyciski.rejected.connect(self.reject)

        uklad = QVBoxLayout(self)
        uklad.addWidget(etykieta_info)
        uklad.addWidget(self._flaga)
        uklad.addWidget(przyciski)

    def rachunek_vat(self) -> bool:
        return self._flaga.isChecked()


class EkranRachunkiBankowe(QWidget):
    def __init__(self, cfg: Konfiguracja, watek: WatekBazy, parent=None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._watek = watek
        self._kontekst = PowlokaEkranu(
            self, watek, cfg.firma_nip, self._podmiot_zmieniony, na_odswiezenie_kopii=self._pokaz
        )
        self._wiersze: tuple[WierszRachunku, ...] = ()

        self._naglowek = naglowek_ekranu("Kartoteki — Rachunki bankowe")

        # zasłona zajętości — rodzic `self` (żyje tak
        # długo jak ekran), wzorzec `bank.py::NakladkaZajetosci`.
        self._zaslona = NakladkaZajetosci(self)

        # Kafelki KPI — cztery liczby, które ten ekran i tak już liczy z
        # `self._wiersze` (patrz `_odswiez_kafelki`), wyniesione nad tabelę.
        self._kafelek_lista = KafelekLiczby(
            "Rachunków w kartotece", "kartoteki", styl.AKCENT
        )
        self._kafelek_aktywne = KafelekLiczby("Aktywnych", "sukces", styl.SUKCES)
        self._kafelek_nieaktywne = KafelekLiczby(
            "Nieaktywnych", "ostrzezenie", styl.OSTRZEZENIE
        )
        self._kafelek_domyslny = KafelekLiczby(
            "Domyślny rachunek własny", "oczekuje", styl.TEKST_DRUGORZEDNY
        )

        self._tabela = QTableWidget(0, len(_KOLUMNY))
        self._tabela.setHorizontalHeaderLabels(_KOLUMNY)
        zastosuj_wyglad_tabeli(self._tabela)
        self._tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        naglowek_tabeli = self._tabela.horizontalHeader()
        naglowek_tabeli.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._tabela.selectionModel().selectionChanged.connect(self._selekcja_zmieniona)

        # Tabela BEZ
        # ŻADNEGO wiersza pokazuje `_pusty_stan` zamiast siebie — inaczej
        # niż w wymaganiu (c) niżej (`_werdykt`), które ostrzega DALEJ
        # nawet gdy tabela ma wiersze (brak domyślnego rachunku własnego).
        # Dwa różne stany, dwa różne widżety.
        self._pusty_stan = PustyStan(stan=STAN_INFORMACJA, ilustracja="pusty-bank")
        self._stos_lista = QStackedWidget()
        self._stos_lista.addWidget(self._tabela)
        self._stos_lista.addWidget(self._pusty_stan)

        # Panel „Szczegóły rekordu" (prawa kolumna) — te same pola,
        # które tabela już pokazuje w wierszu,
        # tylko czytelne bez przewijania w bok. Placeholder zamiast
        # pustego panelu, dopóki nic nie jest zaznaczone.
        self._szczegoly_puste = QLabel(
            "Zaznacz rachunek w tabeli, aby zobaczyć jego szczegóły."
        )
        self._szczegoly_puste.setWordWrap(True)
        self._panel_szczegolow = PanelSzczegolow()
        self._panel_szczegolow.setVisible(False)

        # Zawsze widoczne — nie tylko przy pustej tabeli, patrz docstring
        # modułu, wymaganie (c).
        self._werdykt = QLabel()
        self._werdykt.setWordWrap(True)

        self._przycisk_dodaj = QPushButton("+ Dodaj rachunek…")
        self._przycisk_dodaj.setProperty("rola", "glowny")
        self._przycisk_dodaj.clicked.connect(self._dodaj_rachunek)
        self._przycisk_domyslny = QPushButton("Ustaw jako domyślny")
        self._przycisk_domyslny.setEnabled(False)
        self._przycisk_domyslny.clicked.connect(self._ustaw_domyslny)
        self._przycisk_dezaktywuj = QPushButton("Dezaktywuj…")
        self._przycisk_dezaktywuj.setEnabled(False)
        self._przycisk_dezaktywuj.clicked.connect(self._dezaktywuj)
        self._przycisk_waluta = QPushButton("Ustaw walutę…")
        self._przycisk_waluta.setEnabled(False)
        self._przycisk_waluta.clicked.connect(self._ustaw_walute)
        self._przycisk_vat = QPushButton("Rachunek VAT…")
        self._przycisk_vat.setEnabled(False)
        self._przycisk_vat.clicked.connect(self._ustaw_vat)

        pasek_akcji = QHBoxLayout()
        pasek_akcji.addWidget(self._przycisk_dodaj)
        pasek_akcji.addWidget(self._przycisk_domyslny)
        pasek_akcji.addWidget(self._przycisk_dezaktywuj)
        pasek_akcji.addWidget(self._przycisk_waluta)
        pasek_akcji.addWidget(self._przycisk_vat)
        pasek_akcji.addStretch()

        kafelki = QHBoxLayout()
        kafelki.setSpacing(styl.ODSTEP_M)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_aktywne,
            self._kafelek_nieaktywne,
            self._kafelek_domyslny,
        ):
            kafelki.addWidget(kafelek)

        karta_lista = Karta("Rachunki bankowe")
        karta_lista.dodaj(_owin(pasek_akcji))
        karta_lista.dodaj(self._stos_lista)
        karta_lista.dodaj(self._werdykt)

        karta_szczegoly = Karta("Szczegóły rekordu")
        karta_szczegoly.dodaj(self._szczegoly_puste)
        karta_szczegoly.dodaj(self._panel_szczegolow)

        # Karty jedna POD drugą, nie obok siebie: tabela ma dziewięć
        # kolumn (`_KOLUMNY`) i przy karcie szczegółów obok siebie
        # (2:1) nagłówki „Obowiązuje od"/„Obowiązuje do" ucinały się do
        # „bowiązuje o"/„bowiązuje d" — zmierzone na zrzucie, nie
        # zgadnięte. Pełna szerokość karty listy jest tu ważniejsza niż
        # panel widoczny bez przewijania.
        wiersz_glowny = QVBoxLayout()
        wiersz_glowny.setSpacing(styl.ODSTEP_L)
        wiersz_glowny.addWidget(karta_lista)
        wiersz_glowny.addWidget(karta_szczegoly)

        tresc = QWidget()
        uklad_tresci = QVBoxLayout(tresc)
        uklad_tresci.setSpacing(styl.ODSTEP_L)
        uklad_tresci.addWidget(self._naglowek)
        uklad_tresci.addLayout(kafelki)
        uklad_tresci.addLayout(wiersz_glowny)

        # Obszar przewijania — patrz `screens/kontrahenci.py`, ten sam
        # powód: karty i tabela razem mogą przerosnąć `1180 × 820`.
        przewijanie = QScrollArea()
        przewijanie.setWidget(tresc)
        przewijanie.setWidgetResizable(True)
        przewijanie.setFrameShape(QScrollArea.Shape.NoFrame)

        uklad = QVBoxLayout(self)
        uklad.setContentsMargins(0, 0, 0, 0)
        uklad.addWidget(przewijanie)

        self._watek.wynik_gotowy.connect(self._wynik_gotowy)
        router = self._watek.router_bledow
        for id_polecenia in (
            _POL_LISTA,
            _POL_DODAJ,
            _POL_USTAW_DOMYSLNY,
            _POL_DEZAKTYWUJ,
            _POL_USTAW_WALUTE,
            _POL_USTAW_VAT,
        ):
            router.zarejestruj(id_polecenia, self._blad)

        # Dopiero TERAZ, po `connect`/rejestracji routera wyżej —
        # wyścig opisany w `gui/screens/vat_jpk.py`: wysłanie
        # polecenia PRZED podłączeniem sygnału ryzykuje odpowiedź bez
        # słuchacza. Ekran samoładujący się w `__init__`, nie wołany z
        # `OknoGlowne._odswiez_dane` — ten sam wzorzec co
        # `EkranProfilePodatkowe`/`EkranProfileUbezpieczeniowe`, oba
        # sąsiedzi w grupie „Kartoteki".
        self._pokaz()

    # --- pobieranie danych ---

    def _pokaz(self) -> None:
        self._ustaw_zajety(True)
        self._kontekst.wyslij(self._watek, _POL_LISTA, polecenia.pobierz_wiersze_rachunkow)

    def _podmiot_zmieniony(self, entity_id: str) -> None:
        # zlecenie w locie z opuszczonego
        # podmiotu nigdy nie wróci na ten ekran (`_kontekst.przyjmij`
        # odrzuci je jako zaległe) — bez jawnego `ukryj` tutaj zasłona
        # zostałaby stanem NA STAŁE, gdyby `_pokaz` niżej kiedyś
        # przestał bezwarunkowo ją podnosić na nowo. Wzorzec: `bank.py::
        # _podmiot_zmieniony`.
        self._zaslona.ukryj()
        self._wiersze = ()
        self._tabela.setRowCount(0)
        self._werdykt.setText("")
        # Przełączenie podmiotu pokazuje TABELĘ (pustą, bez twierdzenia),
        # nie `_pusty_stan` — ekran jeszcze nic nie sprawdził dla nowego
        # podmiotu (ten sam wzorzec co `kontrahenci.py::_podmiot_zmieniony`).
        self._stos_lista.setCurrentWidget(self._tabela)
        for kafelek in (
            self._kafelek_lista,
            self._kafelek_aktywne,
            self._kafelek_nieaktywne,
            self._kafelek_domyslny,
        ):
            kafelek.ustaw_nieznana()
        self._selekcja_zmieniona()
        # Ekran samoładujący się w `__init__` (patrz komentarz przy
        # `self._pokaz` tam) NIE jest na liście `OknoGlowne._odswiez_
        # dane` — nikt z zewnątrz nie zleci mu odświeżenia po
        # przełączeniu podmiotu. Bez tego wywołania czyszczenie wyżej
        # zostałoby stanem NA ZAWSZE: właściciel widziałby pustą tabelę
        # (albo, gdyby czyszczenia tu nie było wcale, dane POPRZEDNIEGO
        # podmiotu) aż do ręcznego odejścia z ekranu i powrotu. `_pokaz`
        # woła PO podbiciu rewizji przez `KontekstPowloki` (ten sam
        # porządek co `OknoGlowne._podmiot_zmieniony`), więc zlecenie
        # niesie już rewizję NOWEGO podmiotu.
        self._pokaz()

    # --- routing wyników ---

    def _wynik_gotowy(self, id_polecenia: object, wynik: object) -> None:
        if not self._kontekst.przyjmij(id_polecenia):
            return
        if id_polecenia == _POL_LISTA:
            self._ustaw_zajety(False)
            self._pokaz_dane(wynik)  # type: ignore[arg-type]
        elif id_polecenia == _POL_DODAJ:
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_USTAW_DOMYSLNY:
            self._ustaw_zajety(False)
            # Wymaganie (a): skutek OPUSZCZA ten ekran — zdanie mówi to
            # wprost, nie tylko odświeża wiersz w tabeli.
            QMessageBox.information(
                self,
                "Rachunek domyślny ustawiony",
                "Ten rachunek pojawi się na kolejnych wystawianych "
                "fakturach sprzedaży. Zmiana obowiązuje od teraz — nie "
                "dotyka faktur już wystawionych (numer rachunku na "
                "fakturze jest migawką z chwili wystawienia).",
            )
            self._pokaz()
        elif id_polecenia == _POL_DEZAKTYWUJ:
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_USTAW_WALUTE:
            self._ustaw_zajety(False)
            self._pokaz()
        elif id_polecenia == _POL_USTAW_VAT:
            self._ustaw_zajety(False)
            self._pokaz()

    def _pokaz_dane(self, wiersze: tuple[WierszRachunku, ...]) -> None:
        self._wiersze = wiersze
        self._tabela.setRowCount(len(wiersze))
        for i, w in enumerate(wiersze):
            self._tabela.setItem(i, 0, QTableWidgetItem(w.wlasciciel_nazwa))
            self._tabela.setItem(i, 1, QTableWidgetItem(_etykieta(_ETYKIETY_TYPU, w.wlasciciel_typ)))
            self._tabela.setItem(i, 2, QTableWidgetItem(w.iban))
            self._tabela.setItem(i, 3, QTableWidgetItem(w.nazwa_banku or ""))
            self._tabela.setItem(i, 4, QTableWidgetItem(w.waluta or ""))
            self._tabela.setItem(i, 5, QTableWidgetItem(_etykieta(_ETYKIETY_ZRODLA, w.zrodlo)))
            biala_lista = _etykieta(_ETYKIETY_STANU_RACHUNKU, w.biala_lista_status)
            if w.biala_lista_data:
                dopisek = "błąd zapytania, " if w.biala_lista_status == "niesprawdzony" else ""
                biala_lista += f" ({dopisek}{w.biala_lista_data.isoformat()})"
            self._tabela.setItem(i, 6, QTableWidgetItem(biala_lista))
            self._tabela.setItem(i, 7, QTableWidgetItem("Aktywny" if w.aktywny else "NIEAKTYWNY"))
            self._tabela.setItem(i, 8, QTableWidgetItem("Domyślny" if w.domyslny else ""))

        self._odswiez_werdykt()
        self._odswiez_kafelki()
        self._selekcja_zmieniona()

    def _odswiez_kafelki(self) -> None:
        aktywne = sum(1 for w in self._wiersze if w.aktywny)
        self._kafelek_lista.ustaw(str(len(self._wiersze)))
        self._kafelek_aktywne.ustaw(str(aktywne))
        self._kafelek_nieaktywne.ustaw(str(len(self._wiersze) - aktywne))
        self._kafelek_domyslny.ustaw(
            "TAK" if self._ma_domyslny_wlasny_aktywny() else "BRAK"
        )

    def _ma_domyslny_wlasny_aktywny(self) -> bool:
        # Ten sam predykat co `faktury.wystaw._rachunek_wlasny_domyslny`
        # (SELECT ... WHERE wlasciciel_typ='wlasny' AND aktywny=1 AND
        # domyslny=1) — patrz docstring modułu, wymaganie (c).
        return any(
            w.wlasciciel_typ == "wlasny" and w.aktywny and w.domyslny for w in self._wiersze
        )

    def _odswiez_werdykt(self) -> None:
        if not self._wiersze:
            # Stan naprawdę pusty (żaden rachunek w kartotece) — `_pusty_
            # stan` zastępuje tabelę i sam niesie oba zdania (wymaganie
            # c: bez rachunku żadna faktura się nie wystawi).
            # `_werdykt` zostaje pusty, żeby to samo zdanie nie wisiało
            # dwa razy na ekranie.
            self._werdykt.setText("")
            self._pusty_stan.ustaw(
                STAN_INFORMACJA,
                "pusty-bank",
                naglowek="Brak rachunków — program nie wystawi żadnej faktury",
                opis=(
                    "Bez własnego rachunku oznaczonego jako domyślny program "
                    "odmówi wystawienia KAŻDEJ faktury sprzedaży — dodaj "
                    "rachunek przyciskiem „+ Dodaj rachunek…” i oznacz go "
                    "jako domyślny."
                ),
            )
            self._stos_lista.setCurrentWidget(self._pusty_stan)
            return
        self._stos_lista.setCurrentWidget(self._tabela)
        if not self._ma_domyslny_wlasny_aktywny():
            self._werdykt.setText(
                "Brak domyślnego, aktywnego rachunku własnego. Program "
                "odmówi wystawienia faktury sprzedaży, dopóki jeden z "
                "rachunków własnych nie zostanie oznaczony jako domyślny."
            )
        else:
            self._werdykt.setText("")

    def _blad(self, id_polecenia: object, wyjatek: BaseException) -> None:
        #: `_wynik_gotowy` wyżej ma tę zapadkę, `_blad` jej nie
        # miała — błąd zaległego zlecenia (z podmiotu, który właściciel
        # już opuścił) pokazywałby okno komunikatu opisujące podmiot,
        # który nie jest już na ekranie.
        if not self._kontekst.przyjmij(id_polecenia):
            return
        self._ustaw_zajety(False)
        pokaz_blad_domenowy(self, wyjatek)

    # --- selekcja i stan przycisków ---

    def _zaznaczony_wiersz(self) -> WierszRachunku | None:
        indeksy = self._tabela.selectionModel().selectedRows()
        if not indeksy:
            return None
        wiersz = indeksy[0].row()
        return self._wiersze[wiersz] if wiersz < len(self._wiersze) else None

    def _ustaw_szczegoly(self, w: WierszRachunku | None) -> None:
        """Panel „Szczegóły rekordu" — te same
        pola co kolumny tabeli, dla wiersza zaznaczonego w tej chwili.
        Placeholder zamiast panelu, dopóki nic nie jest zaznaczone —
        pusty `PanelSzczegolow` wyglądałby jak usterka, nie jak stan."""
        if w is None:
            self._panel_szczegolow.setVisible(False)
            self._szczegoly_puste.setVisible(True)
            return
        biala_lista = _etykieta(_ETYKIETY_STANU_RACHUNKU, w.biala_lista_status)
        if w.biala_lista_data:
            dopisek = "błąd zapytania, " if w.biala_lista_status == "niesprawdzony" else ""
            biala_lista += f" ({dopisek}{w.biala_lista_data.isoformat()})"
        self._panel_szczegolow.ustaw(
            (
                ("Właściciel", w.wlasciciel_nazwa),
                ("Typ", _etykieta(_ETYKIETY_TYPU, w.wlasciciel_typ)),
                ("IBAN", w.iban),
                ("Bank", w.nazwa_banku or ""),
                ("Waluta", w.waluta or ""),
                ("Źródło", _etykieta(_ETYKIETY_ZRODLA, w.zrodlo)),
                ("Biała lista VAT", biala_lista),
                ("Status", "Aktywny" if w.aktywny else "NIEAKTYWNY"),
                ("Domyślny", "Tak" if w.domyslny else "Nie"),
                ("Rachunek VAT", "Tak" if w.rachunek_vat else "Nie"),
            )
        )
        self._szczegoly_puste.setVisible(False)
        self._panel_szczegolow.setVisible(True)

    def _selekcja_zmieniona(self) -> None:
        w = self._zaznaczony_wiersz()
        self._ustaw_szczegoly(w)

        # „Ustaw jako domyślny" — bramka widoczna PRZED kliknięciem,
        # patrz docstring modułu.
        moze_byc_domyslny = (
            w is not None and w.wlasciciel_typ == "wlasny" and w.aktywny and not w.domyslny
        )
        self._przycisk_domyslny.setEnabled(moze_byc_domyslny)
        if w is None or moze_byc_domyslny:
            self._przycisk_domyslny.setToolTip("")
        elif w.domyslny:
            self._przycisk_domyslny.setToolTip("Ten rachunek już jest domyślny.")
        elif w.wlasciciel_typ != "wlasny":
            self._przycisk_domyslny.setToolTip(
                "Rachunkiem domyślnym może być wyłącznie rachunek własny."
            )
        else:
            self._przycisk_domyslny.setToolTip("Rachunek jest nieaktywny.")

        # „Dezaktywuj…" — wymaganie (b): rachunek DOMYŚLNY jest
        # wyłączony Z POWODEM, zanim właściciel w ogóle kliknie, zamiast
        # pokazać `BankError` dopiero po nieudanej próbie.
        self._przycisk_waluta.setEnabled(w is not None)
        self._przycisk_vat.setEnabled(w is not None and w.wlasciciel_typ == "wlasny" and w.aktywny)
        mozna_dezaktywowac = w is not None and w.aktywny and not w.domyslny
        self._przycisk_dezaktywuj.setEnabled(mozna_dezaktywowac)
        if w is None or mozna_dezaktywowac:
            self._przycisk_dezaktywuj.setToolTip("")
        elif not w.aktywny:
            self._przycisk_dezaktywuj.setToolTip("Rachunek jest już nieaktywny.")
        else:
            self._przycisk_dezaktywuj.setToolTip(
                "Nie można dezaktywować rachunku domyślnego — ustaw inny "
                "rachunek jako domyślny przed dezaktywacją tego "
                "(CHECK domyslny=0 OR aktywny=1, migracja 0026)."
            )

    def _ustaw_zajety(self, zajety: bool) -> None:
        self._przycisk_dodaj.setEnabled(not zajety)
        if zajety:
            self._przycisk_domyslny.setEnabled(False)
            self._przycisk_dezaktywuj.setEnabled(False)
            self._przycisk_waluta.setEnabled(False)
            self._przycisk_vat.setEnabled(False)
            self._zaslona.pokaz("Wczytywanie danych…")
        else:
            self._selekcja_zmieniona()
            self._zaslona.ukryj()

    # --- akcje ---

    def _dodaj_rachunek(self) -> None:
        domyslna_nazwa = self._cfg.dane_surowe.get("firma", {}).get("nazwa", "")
        dialog = _DodajRachunekDialog(domyslna_nazwa, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DODAJ,
            polecenia.dodaj_rachunek,
            wlasciciel_nazwa=dialog.nazwa(),
            iban=dialog.iban(),
            nazwa_banku=dialog.bank(),
            waluta=dialog.waluta(),
            domyslny=dialog.domyslny(),
        )

    def _ustaw_domyslny(self) -> None:
        w = self._zaznaczony_wiersz()
        if w is None:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek, _POL_USTAW_DOMYSLNY, polecenia.ustaw_rachunek_domyslny, w.rachunek_id
        )

    def _ustaw_walute(self) -> None:
        w = self._zaznaczony_wiersz()
        if w is None:
            return
        dialog = _UstawWaluteDialog(w.iban, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USTAW_WALUTE,
            polecenia.ustaw_walute_rachunku,
            w.rachunek_id,
            dialog.waluta(),
        )

    def _ustaw_vat(self) -> None:
        w = self._zaznaczony_wiersz()
        if w is None:
            return
        dialog = _UstawFlageVatDialog(w.iban, w.rachunek_vat, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_USTAW_VAT,
            polecenia.ustaw_rachunek_vat,
            w.rachunek_id,
            dialog.rachunek_vat(),
        )

    def _dezaktywuj(self) -> None:
        w = self._zaznaczony_wiersz()
        if w is None:
            return
        dialog = _PowodDezaktywacjiDialog(w.iban, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ustaw_zajety(True)
        self._kontekst.wyslij(
            self._watek,
            _POL_DEZAKTYWUJ,
            polecenia.dezaktywuj_rachunek,
            w.rachunek_id,
            powod=dialog.powod(),
        )
